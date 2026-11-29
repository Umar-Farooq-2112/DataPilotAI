"""R17/AC17: the chaos test. Starts `CHAOS_RUN_COUNT` runs of a short, deterministic workflow
across `CHAOS_WORKER_COUNT` real worker processes (`python -m apps.worker.main`), `SIGKILL`s a
random worker every 2-5 seconds and replaces it, then asserts: every run reaches `succeeded`, each
run's `_test_effect` side effect happened exactly once (one `test_effects` row per run), and no
step is stuck past 60 seconds.

Defaults are small (`CHAOS_RUN_COUNT=20`, two minutes of chaos) so this is at least runnable as a
quick smoke check; the nightly job sets `CHAOS_RUN_COUNT=1000` and a longer `CHAOS_DURATION_SECONDS`
per R17/AC17's "1,000 runs ... in the nightly job". `pytest.mark.skipif` on Windows: `SIGKILL`/
process-group semantics this test relies on are POSIX-only (same reasoning as
`tests/integration/test_worker.py`), and this sandbox additionally has no working Docker
connectivity, so this test could not be executed while writing it either way — see this spec's
final report for what was and wasn't verified.
"""

from __future__ import annotations

import os
import random
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from core.common.ids import new_id
from core.common.registry import Base
from tests.conftest import DEFAULT_ENV

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="SIGKILL/process-group semantics are POSIX-only; this runs in CI/Docker on Linux.",
)

RUN_COUNT = int(os.environ.get("CHAOS_RUN_COUNT", "20"))
WORKER_COUNT = int(os.environ.get("CHAOS_WORKER_COUNT", "4"))
DURATION_SECONDS = int(os.environ.get("CHAOS_DURATION_SECONDS", "120"))
KILL_MIN_INTERVAL = 2
KILL_MAX_INTERVAL = 5
STUCK_STEP_SECONDS = 60

WORKFLOW_DEFINITION = {
    "schema_version": 1,
    "name": "chaos",
    "trigger": {"type": "manual", "config": {}},
    "nodes": [
        {
            "id": "xform",
            "type": "transform",
            "version": 1,
            "config": {"source": "trigger.rows", "operations": [{"op": "count"}]},
        },
        {"id": "cond", "type": "condition", "version": 1, "config": {"expr": "xform.result >= 0"}},
        {
            "id": "effect",
            "type": "_test_effect",
            "version": 1,
            "config": {"fingerprint": "chaos"},
        },
    ],
    "edges": [
        {"from": "xform", "to": "cond"},
        {"from": "cond", "to": "effect", "when": "true"},
    ],
}


@pytest.fixture(scope="module")
def containers() -> Iterator[tuple[str, str]]:
    with (
        PostgresContainer(
            "postgres:16-alpine", username="datapilot", password="datapilot", dbname="datapilot"
        ) as postgres,
        RedisContainer("redis:7-alpine") as redis_container,
    ):
        db_url = postgres.get_connection_url().replace("psycopg2", "psycopg")
        redis_url = (
            f"redis://{redis_container.get_container_host_ip()}:"
            f"{redis_container.get_exposed_port(6379)}/0"
        )
        env = dict(os.environ)
        env.update(DEFAULT_ENV)
        env["DATABASE_URL"] = db_url
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True)
        yield db_url, redis_url


def _worker_env(db_url: str, redis_url: str, worker_index: int) -> dict[str, str]:
    env = dict(os.environ)
    env.update(DEFAULT_ENV)
    env["DATABASE_URL"] = db_url
    env["REDIS_URL"] = redis_url
    env["WORKER_HEARTBEAT_FILE"] = f"/tmp/datapilot-chaos-heartbeat-{worker_index}-{os.getpid()}"
    # Short lease/heartbeat so a killed worker's lease is reaped quickly (R5's "resumes within 30
    # seconds" target), independent of the production defaults.
    env["STEP_LEASE_SECONDS"] = "5"
    env["STEP_HEARTBEAT_SECONDS"] = "2"
    env["WORKER_CONCURRENCY"] = "4"
    return env


def _spawn_worker(db_url: str, redis_url: str, worker_index: int) -> subprocess.Popen[bytes]:
    env = _worker_env(db_url, redis_url, worker_index)
    return subprocess.Popen(
        [sys.executable, "-m", "apps.worker.main"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _seed_runs(engine: Engine, count: int) -> list[str]:
    runs = Base.metadata.tables["runs"]
    steps = Base.metadata.tables["steps"]
    step_queue = Base.metadata.tables["step_queue"]
    tenants = Base.metadata.tables["tenants"]

    tenant_id = new_id("ten")
    run_ids = []
    with engine.begin() as conn:
        conn.execute(tenants.insert().values(id=tenant_id, name="Chaos"))
        for _ in range(count):
            run_id = new_id("run")
            step_id = new_id("stp")
            conn.execute(
                runs.insert().values(
                    id=run_id,
                    tenant_id=tenant_id,
                    kind="tool",
                    mode="live",
                    trigger_type="manual",
                    status="queued",
                    definition=WORKFLOW_DEFINITION,
                    input={"rows": [1, 2, 3]},
                )
            )
            conn.execute(
                steps.insert().values(
                    id=step_id,
                    tenant_id=tenant_id,
                    run_id=run_id,
                    node_id="xform",
                    node_type="transform",
                    attempt=1,
                    status="pending",
                    input={"trigger": {"rows": [1, 2, 3]}},
                )
            )
            conn.execute(
                step_queue.insert().values(
                    id=new_id("q"), tenant_id=tenant_id, step_id=step_id, ready_at=datetime.now(UTC)
                )
            )
            run_ids.append(run_id)
    return run_ids


def test_chaos_zero_lost_runs_zero_duplicate_effects(containers: tuple[str, str]) -> None:
    db_url, redis_url = containers
    engine = create_engine(db_url)  # psycopg3's sync driver works with create_engine too.

    run_ids = _seed_runs(engine, RUN_COUNT)

    workers = [_spawn_worker(db_url, redis_url, i) for i in range(WORKER_COUNT)]
    deadline = time.monotonic() + DURATION_SECONDS
    next_kill = time.monotonic() + random.uniform(KILL_MIN_INTERVAL, KILL_MAX_INTERVAL)

    try:
        while time.monotonic() < deadline:
            now = time.monotonic()
            if now >= next_kill:
                victim_index = random.randrange(len(workers))
                victim = workers[victim_index]
                if victim.poll() is None:
                    victim.send_signal(signal.SIGKILL)  # type: ignore[attr-defined]
                    victim.wait(timeout=5)
                workers[victim_index] = _spawn_worker(db_url, redis_url, victim_index)
                next_kill = now + random.uniform(KILL_MIN_INTERVAL, KILL_MAX_INTERVAL)

            with engine.connect() as conn:
                remaining = conn.execute(
                    text(
                        "SELECT count(*) FROM runs WHERE id = ANY(:ids) "
                        "AND status NOT IN ('succeeded', 'failed', 'cancelled')"
                    ),
                    {"ids": run_ids},
                ).scalar_one()
            if remaining == 0:
                break
            time.sleep(1)
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.send_signal(signal.SIGTERM)
        for worker in workers:
            try:
                worker.wait(timeout=10)
            except subprocess.TimeoutExpired:
                worker.kill()

    with engine.connect() as conn:
        statuses = conn.execute(
            text("SELECT status, count(*) FROM runs WHERE id = ANY(:ids) GROUP BY status"),
            {"ids": run_ids},
        ).all()
        status_counts: dict[str, int] = dict(statuses)
        assert status_counts == {"succeeded": RUN_COUNT}, (
            f"expected all {RUN_COUNT} runs to succeed, got {status_counts}"
        )

        effect_rows = conn.execute(
            text(
                "SELECT run_id, count(*) FROM test_effects WHERE run_id = ANY(:ids) GROUP BY run_id"
            ),
            {"ids": run_ids},
        ).all()
        assert len(effect_rows) == RUN_COUNT
        assert all(count == 1 for _run_id, count in effect_rows), (
            "every run's _test_effect must have run exactly once"
        )

        stuck = conn.execute(
            text(
                "SELECT id FROM steps WHERE run_id = ANY(:ids) AND status = 'running' "
                "AND started_at < now() - make_interval(secs => :stuck_seconds)"
            ),
            {"ids": run_ids, "stuck_seconds": STUCK_STEP_SECONDS},
        ).all()
        assert stuck == [], f"steps stuck past {STUCK_STEP_SECONDS}s: {stuck}"
