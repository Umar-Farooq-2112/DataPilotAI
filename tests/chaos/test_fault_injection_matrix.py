"""WS8's fault-injection matrix (see `docs/research/primers/WS8-safe-execution.md` and the
owner-delegated decision at its bottom): one test per step-boundary kind the real engine has,
extending `tests/chaos/test_chaos.py`'s pattern (real `python -m apps.worker.main` processes,
testcontainers Postgres+Redis, no customer data) from "kill at a random point" into "kill
deliberately at this specific boundary".

Boundary kinds, confirmed against the actual code (`core/engine/runner.py`, `core/engine/
sideeffects.py`, `core/channels/mcp/webhooks.py`, `core/undo/service.py`) rather than assumed:

  (a) claimed-not-yet-effected  -- a worker has claimed the step and created its `step_attempts`
      row, but the node hasn't started any `ctx.side_effect` yet (`core/engine/runner.py`'s
      `execute_claimed_step`, before `block.run` reaches a side effect).
  (b) effected-not-yet-marked-done -- the side effect's real write already happened, but
      `side_effects.status` is still `'started'`, not `'done'` (exactly the crash window
      `core/engine/sideeffects.py`'s `SideEffectRunner.__call__` docstring describes and its
      `reconcile` parameter exists to recover from).
  (c) step-succeeded-run-not-drained -- one step of a multi-step run is fully materialized
      (`succeeded`, its side effect `done`) while a sibling/downstream step is still pending, i.e.
      a crash between one step's own durability boundary and the run as a whole reaching a
      terminal state.
  (d) webhook-mid-delivery -- a worker has claimed a `tool_webhook_deliveries` row (`status=
      'delivering'`, `core/channels/mcp/webhooks.py`'s `claim_delivery`) and is mid-HTTP-call when
      it dies, before `deliver_one` can record the outcome.
  (e) undo-mid-batch -- `core/undo/service.py`'s `apply_undo` dies between two of its per-entry
      commits (its own docstring/comment already names the exact gap: the customer-row commit and
      the `undo_log.undo_status` commit are not atomic with each other).

Timing honesty (per the primer's own "name it, don't hide it" instruction): (a)-(d) are targeted
by polling real engine state every 50ms and killing as soon as the target condition is observed
true in the database, not by a blind wall-clock interval like `test_chaos.py` -- this is more
precise than pure timing, but still has up to one poll interval (50ms) of slop, and (b)/(c)/(d)
widen their own true window with a deliberate delay (a test-only `delay_after_effect_seconds` on
`_test_effect`, a slow-responding fake webhook receiver) so a 50ms poll can reliably land inside
it. (e) has no equivalent state signal to poll (`apply_undo` exposes no "mid-batch" marker), so it
falls back to `test_chaos.py`'s own original technique: a short fixed sleep after starting the
subprocess, then a kill if it's still running -- a genuine timing guess, not a precise hit.

Each boundary gets its own single worker process (not `test_chaos.py`'s pool of 4): running one
worker at a time makes "kill the process holding this step/delivery/batch" unambiguous, at the
cost of not also exercising multi-worker contention -- `test_chaos.py` already covers that angle,
this file's job is boundary precision, not concurrency.

Same `pytest.mark.skipif` as `test_chaos.py`, for the same reason (`SIGKILL`/process-group
semantics are POSIX-only): this could not be executed on this Windows host while writing it
either. Verified here: imports cleanly, typechecks (`mypy --strict`), and `pytest --collect-only`s
without error -- the same bar `test_chaos.py` itself was held to (see its own module docstring).
No fault was actually injected or observed; see `docs/research/handoff/WS8.md`.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import psycopg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from core.common.ids import new_id
from core.common.registry import Base
from core.common.secrets import get_secrets_store
from core.common.settings import get_settings
from tests.conftest import DEFAULT_ENV

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="SIGKILL/process-group semantics are POSIX-only; this runs in CI/Docker on Linux.",
)

RUN_COUNT = int(os.environ.get("FAULT_MATRIX_RUN_COUNT", "5"))
POLL_INTERVAL_SECONDS = 0.05
CONDITION_TIMEOUT_SECONDS = 15
TERMINAL_TIMEOUT_SECONDS = 60
EFFECT_DELAY_SECONDS = 2.0
SLEEP_NODE_SECONDS = 2.0
WEBHOOK_RESPONSE_DELAY_SECONDS = 2.0
# `core/channels/mcp/webhooks.py`'s own hardcoded delivery lease (`_LEASE_SECONDS = 60`) and its
# worker's reap poll (`WEBHOOK_REAP_INTERVAL_SECONDS = 30` in `apps/worker/main.py`) are not
# settings-driven the way the step lease is -- a real gap, but one outside this task's scope (not
# a bug in idempotency/undo logic, and changing it would touch the production delivery queue's
# timing for every caller, not just this test). So this boundary's test waits for the real ~90s
# worst case rather than shortening it.
WEBHOOK_LEASE_SECONDS = 60
WEBHOOK_REAP_POLL_SECONDS = 30


def _sleep_then_effect(sleep_seconds: float, fingerprint: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "name": "fault_matrix",
        "trigger": {"type": "manual", "config": {}},
        "nodes": [
            {
                "id": "sleep",
                "type": "_test_sleep",
                "version": 1,
                "config": {"seconds": sleep_seconds},
            },
            {
                "id": "effect",
                "type": "_test_effect",
                "version": 1,
                "config": {"fingerprint": fingerprint},
            },
        ],
        "edges": [{"from": "sleep", "to": "effect"}],
    }


def _delayed_effect_only(fingerprint: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "name": "fault_matrix",
        "trigger": {"type": "manual", "config": {}},
        "nodes": [
            {
                "id": "effect",
                "type": "_test_effect",
                "version": 1,
                "config": {
                    "fingerprint": fingerprint,
                    "delay_after_effect_seconds": EFFECT_DELAY_SECONDS,
                },
            },
        ],
        "edges": [],
    }


def _effect_sleep_effect(fp1: str, fp2: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "name": "fault_matrix",
        "trigger": {"type": "manual", "config": {}},
        "nodes": [
            {"id": "effect1", "type": "_test_effect", "version": 1, "config": {"fingerprint": fp1}},
            {
                "id": "sleep",
                "type": "_test_sleep",
                "version": 1,
                "config": {"seconds": SLEEP_NODE_SECONDS},
            },
            {"id": "effect2", "type": "_test_effect", "version": 1, "config": {"fingerprint": fp2}},
        ],
        "edges": [{"from": "effect1", "to": "sleep"}, {"from": "sleep", "to": "effect2"}],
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


def _worker_env(db_url: str, redis_url: str) -> dict[str, str]:
    env = dict(os.environ)
    env.update(DEFAULT_ENV)
    # Found live (WS8's fault-injection matrix, boundary (d)): `DEFAULT_ENV`'s own generic
    # SECRETS_FILE/SECRETS_MASTER_KEY clobbered a test's own `monkeypatch.setenv` override for
    # these two keys (since `env.update(DEFAULT_ENV)` runs after capturing `os.environ`) - the
    # spawned worker then looked for secrets in the wrong file/under the wrong key, so it could
    # never find a secret the test process itself wrote (e.g. boundary (d)'s webhook secret).
    for key in ("SECRETS_FILE", "SECRETS_MASTER_KEY"):
        if key in os.environ:
            env[key] = os.environ[key]
    env["DATABASE_URL"] = db_url
    env["REDIS_URL"] = redis_url
    env["WORKER_HEARTBEAT_FILE"] = f"/tmp/datapilot-fault-matrix-heartbeat-{os.getpid()}"
    env["STEP_LEASE_SECONDS"] = "5"
    env["STEP_HEARTBEAT_SECONDS"] = "2"
    env["WORKER_CONCURRENCY"] = "1"
    return env


def _spawn_worker(db_url: str, redis_url: str) -> subprocess.Popen[bytes]:
    env = _worker_env(db_url, redis_url)
    return subprocess.Popen(
        [sys.executable, "-m", "apps.worker.main"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _kill_and_replace(
    worker: subprocess.Popen[bytes], db_url: str, redis_url: str
) -> subprocess.Popen[bytes]:
    if worker.poll() is None:
        worker.send_signal(signal.SIGKILL)  # type: ignore[attr-defined]
        worker.wait(timeout=5)
    return _spawn_worker(db_url, redis_url)


def _stop_worker(worker: subprocess.Popen[bytes]) -> None:
    if worker.poll() is None:
        worker.send_signal(signal.SIGTERM)
    try:
        worker.wait(timeout=10)
    except subprocess.TimeoutExpired:
        worker.kill()


def _seed_single_run(engine: Engine, definition: dict[str, object]) -> tuple[str, str, str]:
    """Seeds one tenant + one run + its first step/queue entry, mirroring `test_chaos.py`'s
    `_seed_runs` but for a caller-supplied `definition` and exactly one run. Returns
    `(tenant_id, run_id, first_step_id)`."""
    runs = Base.metadata.tables["runs"]
    steps = Base.metadata.tables["steps"]
    step_queue = Base.metadata.tables["step_queue"]
    tenants = Base.metadata.tables["tenants"]

    tenant_id = new_id("ten")
    run_id = new_id("run")
    first_node = definition["nodes"][0]["id"]  # type: ignore[index]
    step_id = new_id("stp")
    with engine.begin() as conn:
        conn.execute(tenants.insert().values(id=tenant_id, name="FaultMatrix"))
        conn.execute(
            runs.insert().values(
                id=run_id,
                tenant_id=tenant_id,
                kind="tool",
                mode="live",
                trigger_type="manual",
                status="queued",
                definition=definition,
                input={},
            )
        )
        conn.execute(
            steps.insert().values(
                id=step_id,
                tenant_id=tenant_id,
                run_id=run_id,
                node_id=first_node,
                node_type=definition["nodes"][0]["type"],  # type: ignore[index]
                attempt=1,
                status="pending",
                input={},
            )
        )
        conn.execute(
            step_queue.insert().values(
                id=new_id("q"), tenant_id=tenant_id, step_id=step_id, ready_at=datetime.now(UTC)
            )
        )
    return tenant_id, run_id, step_id


def _poll_until(
    engine: Engine, predicate_sql: str, params: dict[str, object], *, timeout: float
) -> bool:
    """Polls `predicate_sql` (must return one boolean column) every `POLL_INTERVAL_SECONDS` until
    it's true or `timeout` elapses. Returns whether it was observed true."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            if bool(conn.execute(text(predicate_sql), params).scalar_one()):
                return True
        time.sleep(POLL_INTERVAL_SECONDS)
    return False


def _wait_for_terminal(engine: Engine, run_ids: list[str], *, timeout: float) -> dict[str, int]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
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
        time.sleep(0.2)
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT status, count(*) FROM runs WHERE id = ANY(:ids) GROUP BY status"),
            {"ids": run_ids},
        ).all()
    return dict(rows)


def _effect_counts(engine: Engine, run_ids: list[str]) -> dict[str, int]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT run_id, count(*) FROM test_effects WHERE run_id = ANY(:ids) "
                "GROUP BY run_id"
            ),
            {"ids": run_ids},
        ).all()
    return dict(rows)


# ---- (a)/(b)/(c): claim/effect/drain boundaries, via a single worker + DB-state-polled kill ----


def _run_boundary_matrix(
    db_url: str,
    redis_url: str,
    *,
    make_definition: Callable[[int], dict[str, object]],
    condition_sql: str,
    condition_params: Callable[[str, int], dict[str, object]],
) -> tuple[list[str], dict[str, int]]:
    """Shared driver for boundaries (a)/(b)/(c): for each of `RUN_COUNT` run instances, seeds one
    run, spawns one worker, polls `condition_sql` (parameterized per-run by `condition_params`,
    given both the real `run_id` and the loop index `i` - boundary (c) needs `i` since its
    fingerprints are keyed by `i`, not `run_id`, found live: the original single-arg
    `condition_params(run_id)` built a fingerprint keyed by `run_id` while `make_definition(i)`'s
    own fingerprints were keyed by `i`, so the condition could never match and every kill reported
    a "miss") until true (or times out, recorded as a miss but the run still allowed to finish),
    kills and replaces the worker, then waits for the run to reach a terminal state. Returns
    `(run_ids, hit_counts)` where `hit_counts["hit"]`/`["miss"]` count how many of the `RUN_COUNT`
    kills actually landed inside the target window."""
    engine = create_engine(db_url)
    run_ids: list[str] = []
    hits = 0
    misses = 0

    for i in range(RUN_COUNT):
        definition = make_definition(i)
        _tenant_id, run_id, _step_id = _seed_single_run(engine, definition)
        run_ids.append(run_id)

        worker = _spawn_worker(db_url, redis_url)
        try:
            landed = _poll_until(
                engine,
                condition_sql,
                condition_params(run_id, i),
                timeout=CONDITION_TIMEOUT_SECONDS,
            )
            if landed:
                hits += 1
            else:
                misses += 1
            worker = _kill_and_replace(worker, db_url, redis_url)
            _wait_for_terminal(engine, [run_id], timeout=TERMINAL_TIMEOUT_SECONDS)
        finally:
            _stop_worker(worker)

    return run_ids, {"hit": hits, "miss": misses}


def test_boundary_a_claimed_not_yet_effected(containers: tuple[str, str]) -> None:
    db_url, redis_url = containers
    engine = create_engine(db_url)

    run_ids, timing = _run_boundary_matrix(
        db_url,
        redis_url,
        make_definition=lambda i: _sleep_then_effect(SLEEP_NODE_SECONDS, f"boundary_a_{i}"),
        condition_sql=(
            "SELECT EXISTS (SELECT 1 FROM steps WHERE run_id = :run_id "
            "AND node_type = '_test_sleep' AND status = 'running')"
        ),
        condition_params=lambda run_id, _i: {"run_id": run_id},
    )

    statuses = _wait_for_terminal(engine, run_ids, timeout=TERMINAL_TIMEOUT_SECONDS)
    assert statuses == {"succeeded": RUN_COUNT}, f"expected all runs to succeed, got {statuses}"

    effect_rows = _effect_counts(engine, run_ids)
    assert len(effect_rows) == RUN_COUNT
    assert all(count == 1 for count in effect_rows.values()), (
        "every run's effect must have run exactly once despite the kill before it started"
    )
    assert timing["hit"] >= 1, (
        f"the kill never landed inside the claim-not-yet-effected window: {timing}"
    )


def test_boundary_b_effected_not_yet_marked_done(containers: tuple[str, str]) -> None:
    db_url, redis_url = containers
    engine = create_engine(db_url)

    run_ids, timing = _run_boundary_matrix(
        db_url,
        redis_url,
        make_definition=lambda i: _delayed_effect_only(f"boundary_b_{i}"),
        condition_sql=(
            "SELECT EXISTS (SELECT 1 FROM test_effects WHERE run_id = :run_id) AND EXISTS ("
            "SELECT 1 FROM side_effects se JOIN steps s ON s.id = se.step_id "
            "WHERE s.run_id = :run_id AND se.status = 'started')"
        ),
        condition_params=lambda run_id, _i: {"run_id": run_id},
    )

    statuses = _wait_for_terminal(engine, run_ids, timeout=TERMINAL_TIMEOUT_SECONDS)
    assert statuses == {"succeeded": RUN_COUNT}, f"expected all runs to succeed, got {statuses}"

    effect_rows = _effect_counts(engine, run_ids)
    assert len(effect_rows) == RUN_COUNT
    assert all(count == 1 for count in effect_rows.values()), (
        "the real effect must not be re-run after a crash between 'started' and 'done' -- "
        "`ctx.side_effect`'s own idem-key row is exactly what should prevent that"
    )
    assert timing["hit"] >= 1, (
        f"the kill never landed inside the effected-not-yet-done window: {timing}"
    )


def test_boundary_c_step_succeeded_run_not_drained(containers: tuple[str, str]) -> None:
    db_url, redis_url = containers
    engine = create_engine(db_url)

    run_ids, timing = _run_boundary_matrix(
        db_url,
        redis_url,
        make_definition=lambda i: _effect_sleep_effect(f"boundary_c_1_{i}", f"boundary_c_2_{i}"),
        condition_sql=(
            "SELECT EXISTS (SELECT 1 FROM test_effects WHERE run_id = :run_id "
            "AND fingerprint = :fp1) AND EXISTS (SELECT 1 FROM runs WHERE id = :run_id "
            "AND status NOT IN ('succeeded', 'failed', 'cancelled'))"
        ),
        condition_params=lambda run_id, i: {"run_id": run_id, "fp1": f"boundary_c_1_{i}"},
    )

    statuses = _wait_for_terminal(engine, run_ids, timeout=TERMINAL_TIMEOUT_SECONDS)
    assert statuses == {"succeeded": RUN_COUNT}, f"expected all runs to succeed, got {statuses}"

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT run_id, count(*) FROM test_effects WHERE run_id = ANY(:ids) "
                "GROUP BY run_id"
            ),
            {"ids": run_ids},
        ).all()
    assert dict(rows) == {run_id: 2 for run_id in run_ids}, (
        "each run must show exactly its two effects, no more, no fewer"
    )
    assert timing["hit"] >= 1, (
        f"the kill never landed inside the step-succeeded-run-not-drained window: {timing}"
    )


# ---- (d): webhook mid-delivery --------------------------------------------------------------


class _RecordingWebhookHandler(http.server.BaseHTTPRequestHandler):
    received: list[tuple[str, bytes]] = []  # (Idempotency-Key, body) -- class-level, one per test

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's required name
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        time.sleep(WEBHOOK_RESPONSE_DELAY_SECONDS)
        _RecordingWebhookHandler.received.append((self.headers.get("Idempotency-Key", ""), body))
        self.send_response(200)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        pass  # silence the default stderr access log


def test_boundary_d_webhook_mid_delivery(
    containers: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url, redis_url = containers
    engine = create_engine(db_url)

    _RecordingWebhookHandler.received = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RecordingWebhookHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    receiver_url = f"http://127.0.0.1:{server.server_port}/"

    tenants = Base.metadata.tables["tenants"]
    projects = Base.metadata.tables["projects"]
    connections = Base.metadata.tables["connections"]
    channel_endpoints = Base.metadata.tables["channel_endpoints"]
    mcp_calls = Base.metadata.tables["mcp_calls"]
    deliveries = Base.metadata.tables["tool_webhook_deliveries"]

    tenant_id = new_id("ten")
    project_id = new_id("prj")
    connection_id = new_id("conn")
    endpoint_id = new_id("ep")
    call_id = new_id("mcp")
    delivery_id = new_id("whd")

    # A dummy secret, local-file backed, just like every other test in this suite -- never a real
    # customer credential or webhook signing key.
    secrets_file = f"/tmp/datapilot-fault-matrix-webhook-secret-{os.getpid()}.json"
    monkeypatch.setenv("SECRETS_FILE", secrets_file)
    monkeypatch.setenv("SECRETS_MASTER_KEY", DEFAULT_ENV["SECRETS_MASTER_KEY"])
    get_settings.cache_clear()
    get_secrets_store.cache_clear()
    secret_ref = "secret://mcp-endpoints/" + endpoint_id.lower() + "/webhook"
    asyncio.run(get_secrets_store().put(secret_ref, "fault-matrix-test-secret"))

    with engine.begin() as conn:
        conn.execute(tenants.insert().values(id=tenant_id, name="FaultMatrixWebhook"))
        conn.execute(projects.insert().values(id=project_id, tenant_id=tenant_id, name="proj"))
        conn.execute(
            connections.insert().values(
                id=connection_id,
                tenant_id=tenant_id,
                project_id=project_id,
                name="dummy",
                engine="postgres",
                host="127.0.0.1",
                port=5432,
                database="unused",
                read_secret_ref="secret://connections/unused/read",
            )
        )
        conn.execute(
            channel_endpoints.insert().values(
                id=endpoint_id,
                tenant_id=tenant_id,
                project_id=project_id,
                connection_id=connection_id,
                type="mcp",
                token_hash="unused",
            )
        )
        conn.execute(
            mcp_calls.insert().values(
                id=call_id,
                tenant_id=tenant_id,
                endpoint_id=endpoint_id,
                tool="demo_tool",
                source="mcp",
                status="ok",
                duration_ms=1,
                args_hash="unused",
            )
        )
        conn.execute(
            deliveries.insert().values(
                id=delivery_id,
                tenant_id=tenant_id,
                endpoint_id=endpoint_id,
                mcp_call_id=call_id,
                target_scope="endpoint",
                url=receiver_url,
                secret_ref=secret_ref,
                payload={"tool_name": "demo_tool"},
            )
        )

    worker = _spawn_worker(db_url, redis_url)
    try:
        landed = _poll_until(
            engine,
            "SELECT EXISTS (SELECT 1 FROM tool_webhook_deliveries WHERE id = :id "
            "AND status = 'delivering')",
            {"id": delivery_id},
            timeout=CONDITION_TIMEOUT_SECONDS,
        )
        worker = _kill_and_replace(worker, db_url, redis_url)

        # The delivery lease (60s) and the worker's own reap poll (every 30s) are both real,
        # hardcoded, production constants (see the module docstring's note) -- so recovery here
        # genuinely takes up to ~90s, not a shortened test double of it.
        deadline = time.monotonic() + WEBHOOK_LEASE_SECONDS + WEBHOOK_REAP_POLL_SECONDS + 30
        delivered = False
        while time.monotonic() < deadline:
            with engine.connect() as conn:
                status = conn.execute(
                    text("SELECT status FROM tool_webhook_deliveries WHERE id = :id"),
                    {"id": delivery_id},
                ).scalar_one()
            if status == "delivered":
                delivered = True
                break
            time.sleep(1)
    finally:
        _stop_worker(worker)
        server.shutdown()
        server_thread.join(timeout=5)
        get_settings.cache_clear()

    assert landed, "the kill never landed while the delivery was 'delivering'"
    assert delivered, "the webhook delivery must eventually reach 'delivered', never stuck/lost"

    distinct_keys = {key for key, _body in _RecordingWebhookHandler.received}
    assert distinct_keys == {delivery_id}, (
        "the receiver may see more than one POST (at-least-once delivery is the documented "
        "guarantee), but every one of them must carry the same Idempotency-Key, so a receiver "
        "that dedupes on it (industry-standard practice per the primer) processes it exactly once"
    )


# ---- (e): undo mid-batch -------------------------------------------------------------------

_UNDO_SUBPROCESS_SCRIPT = """
import asyncio
import sys

import core.engine.models  # noqa: F401 (registers `steps`/`runs` for undo_log's own FK)
from core.common.db import get_session_factory
from core.common.secrets import get_secrets_store
from core.common.tenancy import tenant_context
from core.undo.service import apply_undo

tenant_id, step_id, batch_size = sys.argv[1], sys.argv[2], int(sys.argv[3])

async def _run():
    with tenant_context(tenant_id):
        await apply_undo(
            get_session_factory(), get_secrets_store(), step_id=step_id, batch_size=batch_size
        )

asyncio.run(_run())
"""

ACCOUNT_COUNT = 20
ORIGINAL_BALANCE = "100.00"
APPLIED_BALANCE = "200.00"


def test_boundary_e_undo_mid_batch(
    containers: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url, redis_url = containers
    engine = create_engine(db_url)

    tenants = Base.metadata.tables["tenants"]
    projects = Base.metadata.tables["projects"]
    connections = Base.metadata.tables["connections"]
    runs_table = Base.metadata.tables["runs"]
    steps_table = Base.metadata.tables["steps"]
    undo_log = Base.metadata.tables["undo_log"]

    tenant_id = new_id("ten")
    project_id = new_id("prj")
    connection_id = new_id("conn")
    run_id = new_id("run")
    step_id = new_id("stp")

    # The stand-in "customer" table lives in the SAME throwaway Postgres container as the
    # platform schema (same instance the engine itself uses) -- a separate demo table, never real
    # customer data, exactly the scope this task's owner-delegated decision describes.
    admin_dsn = db_url.replace("+psycopg", "")
    admin_conn = psycopg.connect(admin_dsn)
    with admin_conn.cursor() as cur:
        cur.execute("CREATE TABLE fault_matrix_accounts (id integer PRIMARY KEY, balance numeric)")
        for i in range(ACCOUNT_COUNT):
            cur.execute(
                "INSERT INTO fault_matrix_accounts (id, balance) VALUES (%s, %s)",
                (i, ORIGINAL_BALANCE),
            )
    admin_conn.commit()

    before_images: dict[int, dict[str, object]] = {}
    after_images: dict[int, dict[str, object]] = {}
    with admin_conn.cursor() as cur:
        for i in range(ACCOUNT_COUNT):
            cur.execute("SELECT id, balance FROM fault_matrix_accounts WHERE id = %s", (i,))
            row = cur.fetchone()
            assert row is not None
            before_images[i] = {"id": row[0], "balance": str(row[1])}
            cur.execute(
                "UPDATE fault_matrix_accounts SET balance = %s WHERE id = %s", (APPLIED_BALANCE, i)
            )
            cur.execute("SELECT id, balance FROM fault_matrix_accounts WHERE id = %s", (i,))
            row = cur.fetchone()
            assert row is not None
            after_images[i] = {"id": row[0], "balance": str(row[1])}
    admin_conn.commit()
    admin_conn.close()

    settings_env = dict(os.environ)
    settings_env.update(DEFAULT_ENV)
    settings_env["DATABASE_URL"] = db_url
    secrets_file = f"/tmp/datapilot-fault-matrix-undo-secret-{os.getpid()}.json"
    settings_env["SECRETS_FILE"] = secrets_file
    monkeypatch.setenv("SECRETS_FILE", secrets_file)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SECRETS_MASTER_KEY", DEFAULT_ENV["SECRETS_MASTER_KEY"])

    get_settings.cache_clear()
    get_secrets_store.cache_clear()
    # Same container's own admin login, reused as both "read" and "write" -- there is no real
    # customer database here, so there is no separate dp_reader/dp_writer role to create.
    read_ref = f"secret://connections/{connection_id.lower()}/read"
    write_ref = f"secret://connections/{connection_id.lower()}/write"
    login_json = json.dumps({"username": "datapilot", "password": "datapilot"})
    asyncio.run(get_secrets_store().put(read_ref, login_json))
    asyncio.run(get_secrets_store().put(write_ref, login_json))

    with engine.begin() as conn:
        conn.execute(tenants.insert().values(id=tenant_id, name="FaultMatrixUndo"))
        conn.execute(projects.insert().values(id=project_id, tenant_id=tenant_id, name="proj"))
        conn.execute(
            connections.insert().values(
                id=connection_id,
                tenant_id=tenant_id,
                project_id=project_id,
                name="demo",
                engine="postgres",
                # Must be the real, resolvable testcontainers host/port, not a placeholder -
                # found live: `core.common.netguard.resolve_and_validate_host` (correctly)
                # rejects an unresolvable hostname, so `apply_undo`'s connector could never
                # actually reach back into this same container to write the real UPDATEs.
                host=engine.url.host,
                port=engine.url.port,
                database="datapilot",
                read_secret_ref=read_ref,
                write_secret_ref=write_ref,
            )
        )
        conn.execute(
            runs_table.insert().values(
                id=run_id,
                tenant_id=tenant_id,
                kind="tool",
                mode="live",
                trigger_type="manual",
                status="succeeded",
                definition={},
                input={},
            )
        )
        conn.execute(
            steps_table.insert().values(
                id=step_id,
                tenant_id=tenant_id,
                run_id=run_id,
                node_id="db_write",
                node_type="db_write",
                attempt=1,
                status="succeeded",
            )
        )
        now = datetime.now(UTC)
        for i in range(ACCOUNT_COUNT):
            conn.execute(
                undo_log.insert().values(
                    id=new_id("und"),
                    tenant_id=tenant_id,
                    step_id=step_id,
                    connection_id=connection_id,
                    table_name="fault_matrix_accounts",
                    primary_key={"id": i},
                    before=before_images[i],
                    after=after_images[i],
                    applied_at=now,
                    undo_status="none",
                )
            )

    def _run_apply_undo_subprocess(batch_size: int) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            [sys.executable, "-c", _UNDO_SUBPROCESS_SCRIPT, tenant_id, step_id, str(batch_size)],
            env=settings_env,
        )

    # Honest approximation (see module docstring): `apply_undo` exposes no mid-batch state signal
    # to poll the way (a)-(d) do, so this is a genuine timing guess, not a targeted hit --
    # the same category of limitation `test_chaos.py` itself accepts for its own random-interval
    # kill. A fixed short delay after spawning the subprocess, confirmed still running just before
    # the kill (so a too-fast run that already exited is recorded as a miss, not misreported).
    first = _run_apply_undo_subprocess(1)
    time.sleep(0.2)
    landed = first.poll() is None
    if landed:
        first.send_signal(signal.SIGKILL)  # type: ignore[attr-defined]
        first.wait(timeout=5)

    # The retry: a fresh `apply_undo` call, modeling what the undo API route does on a client's
    # retried request (undo is API-triggered, not worker-queued -- see `apps/api/routes/undo.py`
    # -- so there is no automatic durable-queue retry here the way there is for steps/webhooks).
    second = _run_apply_undo_subprocess(1)
    second.wait(timeout=60)

    # Undo fidelity: verify the ACTUAL database state, not just `undo_log.undo_status` -- the
    # module's own documented shortcut (see `core/undo/service.py`'s comment on `apply_undo`)
    # means a crash between its two per-entry commits can leave a correctly-restored row recorded
    # as `'conflict'` rather than `'undone'`, so `undo_status` alone cannot be trusted as the
    # fidelity check here.
    verify_conn = psycopg.connect(admin_dsn)
    with verify_conn.cursor() as cur:
        cur.execute("SELECT id, balance FROM fault_matrix_accounts ORDER BY id")
        final_rows = {row[0]: str(row[1]) for row in cur.fetchall()}
    verify_conn.close()

    mismatches = {
        i: final_rows[i]
        for i in range(ACCOUNT_COUNT)
        if final_rows[i] != before_images[i]["balance"]
    }
    assert mismatches == {}, (
        f"every account must be restored to its exact pre-image balance after the crash+retry, "
        f"got mismatches: {mismatches}"
    )

    with engine.connect() as conn:
        status_counts: dict[str, int] = dict(
            conn.execute(
                text(
                    "SELECT undo_status, count(*) FROM undo_log WHERE step_id = :step_id "
                    "GROUP BY undo_status"
                ),
                {"step_id": step_id},
            ).all()
        )
    # No entry may be left unprocessed ("none") -- that would be a lost undo, the actual invariant
    # this boundary protects. A real row may land as "conflict" due to the documented shortcut
    # above even though it was correctly restored (checked above); that is a known, accepted
    # limitation, not a test failure.
    assert status_counts.get("none", 0) == 0, (
        f"every undo_log entry must be processed (undone or conflict), none left as 'none': "
        f"{status_counts}"
    )
    get_settings.cache_clear()
