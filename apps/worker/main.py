"""Worker process entrypoint (SPEC-003 R7, SPEC-007 R5/R11): connects to Postgres and Redis,
heartbeats every 10s, exits cleanly within 20s of SIGTERM, and runs `WORKER_CONCURRENCY` step
runners, a lease reaper, and (if elected leader) the cron scheduler.
"""

import asyncio
import os
import signal
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.channels.mcp.webhooks import claim_delivery, deliver_one, reap_expired_deliveries
from core.common.db import get_engine, get_session_factory
from core.common.redis import get_redis
from core.common.secrets import get_secrets_store
from core.common.settings import Settings, get_settings
from core.engine import scheduler
from core.engine.runner import (
    claim_step,
    execute_claimed_step,
    heartbeat_lease,
    reap_expired_leases,
)
from core.llm_gateway import get_gateway
from core.observability import metrics, otel_setup
from core.observability.logging import configure_logging, get_logger
from core.observability.system_status import write_scheduler_leader, write_worker_heartbeat

HEARTBEAT_INTERVAL_SECONDS = 10
HEARTBEAT_FILE = os.environ.get("WORKER_HEARTBEAT_FILE", "/tmp/datapilot-worker-heartbeat")
POLL_INTERVAL_SECONDS = 0.5
REAPER_INTERVAL_SECONDS = 10
SCHEDULER_TICK_SECONDS = 5
SHUTDOWN_GRACE_SECONDS = 20
WEBHOOK_POLL_INTERVAL_SECONDS = 1.0
WEBHOOK_REAP_INTERVAL_SECONDS = 30

logger = get_logger("datapilot.worker")


def write_heartbeat_file() -> None:
    with open(HEARTBEAT_FILE, "w") as f:
        f.write(str(time.time()))


async def check_dependencies() -> None:
    async with get_engine().connect() as conn:
        await conn.execute(text("SELECT 1"))
    await get_redis().ping()


async def heartbeat_loop(
    stop_event: asyncio.Event, *, worker_id: str, started_at: datetime, active_steps: set[str]
) -> None:
    settings = get_settings()
    while not stop_event.is_set():
        logger.info("heartbeat")
        write_heartbeat_file()
        try:
            await write_worker_heartbeat(
                get_redis(),
                worker_id,
                started_at=started_at,
                concurrency=settings.worker_concurrency,
                current_steps=len(active_steps),
            )
            metrics.worker_heartbeat_timestamp.set(time.time(), {"worker": worker_id})
        except Exception:  # noqa: BLE001 - Redis being unreachable must not kill the worker
            logger.exception("worker_heartbeat_redis_error")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=HEARTBEAT_INTERVAL_SECONDS)
        except TimeoutError:
            continue


async def reaper_loop(stop_event: asyncio.Event) -> None:
    settings = get_settings()
    session_factory = get_session_factory()
    while not stop_event.is_set():
        try:
            async with session_factory() as session:
                await reap_expired_leases(session, settings=settings)
        except Exception:  # noqa: BLE001 - the reaper must never crash the worker process
            logger.exception("reaper_loop error")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=REAPER_INTERVAL_SECONDS)
        except TimeoutError:
            continue


async def webhook_delivery_loop(stop_event: asyncio.Event, *, worker_id: str) -> None:
    """SPEC-019 R4: claims and delivers tool-call webhook deliveries - one at a time, polling,
    same shape as `step_runner_loop` but for the much simpler webhook queue (no lease heartbeat
    needed: a single signed POST with its own bounded retries finishes well inside the lease)."""
    session_factory = get_session_factory()
    secrets_store = get_secrets_store()
    while not stop_event.is_set():
        delivery_id = None
        try:
            async with session_factory() as session:
                delivery_id = await claim_delivery(session, worker_id=worker_id)
                if delivery_id is not None:
                    await deliver_one(session, secrets_store, delivery_id)
        except Exception:  # noqa: BLE001 - a bug here must not kill the whole worker
            logger.exception("webhook_delivery_loop error", extra={"delivery_id": delivery_id})

        if delivery_id is None:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=WEBHOOK_POLL_INTERVAL_SECONDS)
            except TimeoutError:
                continue


async def webhook_reaper_loop(stop_event: asyncio.Event) -> None:
    session_factory = get_session_factory()
    while not stop_event.is_set():
        try:
            async with session_factory() as session:
                await reap_expired_deliveries(session)
        except Exception:  # noqa: BLE001 - the reaper must never crash the worker process
            logger.exception("webhook_reaper_loop error")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=WEBHOOK_REAP_INTERVAL_SECONDS)
        except TimeoutError:
            continue


async def scheduler_loop(stop_event: asyncio.Event, *, worker_id: str) -> None:
    """R11: one dedicated connection holds the advisory lock for as long as this worker is the
    scheduler leader; losing the connection releases it automatically."""
    settings = get_settings()
    engine = get_engine()
    is_leader = False
    conn = None
    try:
        while not stop_event.is_set():
            if conn is None:
                conn = await engine.connect()
            if not is_leader:
                session = AsyncSession(bind=conn, expire_on_commit=False)
                is_leader = await scheduler.try_acquire_leadership(session)
                await session.close()
                if is_leader:
                    logger.info("scheduler_leader_elected")
                    await scheduler.catch_up_on_startup(get_session_factory(), settings=settings)
            else:
                try:
                    await scheduler.tick(get_session_factory(), settings=settings)
                    await write_scheduler_leader(get_redis(), worker_id)
                except Exception:  # noqa: BLE001 - keep trying; never crash the worker
                    logger.exception("scheduler_tick_error")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=SCHEDULER_TICK_SECONDS)
            except TimeoutError:
                continue
    finally:
        if conn is not None:
            await conn.close()


async def step_runner_loop(
    stop_event: asyncio.Event, worker_id: str, *, active_steps: set[str]
) -> None:
    settings = get_settings()
    session_factory = get_session_factory()
    llm_gateway = get_gateway()
    secrets_store = get_secrets_store()

    while not stop_event.is_set():
        step_id = None
        try:
            async with session_factory() as session:
                step_id = await claim_step(
                    session, worker_id=worker_id, lease_seconds=settings.step_lease_seconds
                )
        except Exception:  # noqa: BLE001
            logger.exception("claim_step error")

        if step_id is None:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=POLL_INTERVAL_SECONDS)
            except TimeoutError:
                continue
            continue

        active_steps.add(step_id)
        heartbeat_task = asyncio.create_task(
            _lease_heartbeat_loop(
                session_factory, step_id=step_id, worker_id=worker_id, settings=settings
            )
        )
        try:
            await execute_claimed_step(
                session_factory,
                step_id=step_id,
                worker_id=worker_id,
                settings=settings,
                llm_gateway=llm_gateway,
                secrets_store=secrets_store,
            )
        except Exception:  # noqa: BLE001 - a bug here must not kill the whole worker
            logger.exception("execute_claimed_step error", extra={"step_id": step_id})
        finally:
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass
            active_steps.discard(step_id)


async def _lease_heartbeat_loop(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    step_id: str,
    worker_id: str,
    settings: Settings,
) -> None:
    """Keeps the claimed step's lease alive while its node runs (R5): node work can take longer
    than `STEP_LEASE_SECONDS`, so the lease must be extended every `STEP_HEARTBEAT_SECONDS`."""
    try:
        while True:
            await asyncio.sleep(settings.step_heartbeat_seconds)
            async with session_factory() as session:
                await heartbeat_lease(
                    session,
                    step_id=step_id,
                    worker_id=worker_id,
                    lease_seconds=settings.step_lease_seconds,
                )
    except asyncio.CancelledError:
        raise


async def run(stop_event: asyncio.Event) -> None:
    await check_dependencies()
    logger.info("worker started")
    settings = get_settings()
    worker_id = f"worker_{uuid.uuid4().hex[:12]}"
    started_at = datetime.now(UTC)
    active_steps: set[str] = set()

    tasks = [
        asyncio.create_task(
            heartbeat_loop(
                stop_event, worker_id=worker_id, started_at=started_at, active_steps=active_steps
            )
        ),
        asyncio.create_task(reaper_loop(stop_event)),
        asyncio.create_task(scheduler_loop(stop_event, worker_id=worker_id)),
        asyncio.create_task(webhook_delivery_loop(stop_event, worker_id=worker_id)),
        asyncio.create_task(webhook_reaper_loop(stop_event)),
    ]
    tasks.extend(
        asyncio.create_task(
            step_runner_loop(stop_event, f"{worker_id}_{i}", active_steps=active_steps)
        )
        for i in range(settings.worker_concurrency)
    )

    await stop_event.wait()
    logger.info("worker stopping")
    done, pending = await asyncio.wait(tasks, timeout=SHUTDOWN_GRACE_SECONDS)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    logger.info("worker stopped")


def main() -> None:
    configure_logging(get_settings().log_level)
    otel_setup.configure(get_settings())
    stop_event = asyncio.Event()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def handle_signal() -> None:
        stop_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, handle_signal)
        except NotImplementedError:
            signal.signal(sig, lambda *_args: handle_signal())

    try:
        loop.run_until_complete(run(stop_event))
    finally:
        loop.close()


if __name__ == "__main__":
    main()
