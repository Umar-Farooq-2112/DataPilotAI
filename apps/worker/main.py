"""Worker process entrypoint (R7): connects to Postgres and Redis, heartbeats every 10s,
exits cleanly within 5s of SIGTERM."""

import asyncio
import os
import signal
import time

from sqlalchemy import text

from core.common.db import get_engine
from core.common.redis import get_redis
from core.common.settings import get_settings
from core.observability.logging import configure_logging, get_logger

HEARTBEAT_INTERVAL_SECONDS = 10
HEARTBEAT_FILE = os.environ.get("WORKER_HEARTBEAT_FILE", "/tmp/datapilot-worker-heartbeat")

logger = get_logger("datapilot.worker")


def write_heartbeat_file() -> None:
    with open(HEARTBEAT_FILE, "w") as f:
        f.write(str(time.time()))


async def check_dependencies() -> None:
    async with get_engine().connect() as conn:
        await conn.execute(text("SELECT 1"))
    await get_redis().ping()


async def run(stop_event: asyncio.Event) -> None:
    await check_dependencies()
    logger.info("worker started")
    while not stop_event.is_set():
        logger.info("heartbeat")
        write_heartbeat_file()
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=HEARTBEAT_INTERVAL_SECONDS)
        except TimeoutError:
            continue
    logger.info("worker stopped")


def main() -> None:
    configure_logging(get_settings().log_level)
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
