import json
import os
import signal
import subprocess
import sys
import tempfile
import time

import pytest
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="SIGTERM graceful-shutdown semantics differ on Windows; verified in CI/Docker on Linux.",
)


def _worker_env(postgres: PostgresContainer, redis: RedisContainer) -> dict[str, str]:
    from tests.conftest import DEFAULT_ENV

    env = dict(os.environ)
    env.update(DEFAULT_ENV)
    env["DATABASE_URL"] = postgres.get_connection_url().replace("psycopg2", "psycopg")
    env["REDIS_URL"] = f"redis://{redis.get_container_host_ip()}:{redis.get_exposed_port(6379)}/0"
    env["WORKER_HEARTBEAT_FILE"] = os.path.join(
        tempfile.gettempdir(), "datapilot-worker-heartbeat-test"
    )
    return env


def test_worker_heartbeats_and_exits_cleanly_on_sigterm() -> None:
    with (
        PostgresContainer("postgres:16-alpine") as postgres,
        RedisContainer("redis:7-alpine") as redis,
    ):
        env = _worker_env(postgres, redis)
        proc = subprocess.Popen(
            [sys.executable, "-m", "apps.worker.main"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        try:
            heartbeats = 0
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline and heartbeats < 2:
                line = proc.stdout.readline() if proc.stdout else ""
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if payload.get("msg") == "heartbeat":
                    heartbeats += 1
            assert heartbeats >= 2, "expected at least two heartbeats within 25 seconds"

            proc.send_signal(signal.SIGTERM)
            exit_code = proc.wait(timeout=5)
            assert exit_code == 0
        finally:
            if proc.poll() is None:
                proc.kill()
