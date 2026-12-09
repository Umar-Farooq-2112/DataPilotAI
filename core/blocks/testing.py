"""Test-only nodes (R18): `_test_sleep`, `_test_effect`, `_test_fail`, plus `_test_suspend` (a
deviation flagged in this spec's "Implemented" section: R18 names only the first three, but
nothing in R14's six implemented nodes ever calls `ctx.suspend` — `approval` still raises
`NodeNotImplemented` until SPEC-009 — so AC8 (suspend/signal/timeout) would otherwise be
untestable; `_test_suspend` is the smallest addition that exercises it). All four are gated the
same way: `_test_only()` raises outside `APP_ENV=test`, and `NodeSpec.internal=True` keeps them out
of `GET /v1/nodes`/`REGISTERED_BLOCK_TYPES`/ordinary user workflows regardless of environment.
"""

from __future__ import annotations

import asyncio
import builtins
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.common.settings import get_settings
from core.engine.errors import NonRetryableError
from core.engine.sideeffects import Done, NotDone


def _test_only() -> None:
    if get_settings().app_env != "test":
        raise RuntimeError("test-only nodes are only available when APP_ENV=test")


class TestSleepConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seconds: float = Field(default=0.0, ge=0, le=120)


class TestSleepOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slept_seconds: float


class TestSleepBlock:
    type = "_test_sleep"
    version = 1
    config_schema: builtins.type[BaseModel] = TestSleepConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        _test_only()
        assert isinstance(config, TestSleepConfig)
        await asyncio.sleep(config.seconds)
        return StepResult(output=TestSleepOutput(slept_seconds=config.seconds).model_dump())


class TestEffectConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fingerprint: str = Field(min_length=1)
    # Test-only (WS8 fault-injection matrix): a delay *after* the real effect row commits but
    # *before* `ctx.side_effect` marks the idem key "done" -- gives a chaos test a deterministic
    # window to kill the worker exactly inside that gap (R7's own documented crash scenario),
    # instead of relying on wall-clock luck like the interval-based kill in test_chaos.py.
    delay_after_effect_seconds: float = Field(default=0.0, ge=0, le=120)


class TestEffectOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ran: bool


class TestEffectBlock:
    type = "_test_effect"
    version = 1
    config_schema: builtins.type[BaseModel] = TestEffectConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        _test_only()
        assert isinstance(config, TestEffectConfig)

        async def _write() -> dict[str, Any]:
            from core.engine.testing_tables import record_test_effect

            await record_test_effect(ctx.run.run_id, config.fingerprint)
            if config.delay_after_effect_seconds:
                await asyncio.sleep(config.delay_after_effect_seconds)
            return {"ran": True}

        async def _reconcile(_side_effect: Any) -> Any:
            # Mirrors a real node's reconciler (e.g. db_write's, which checks the target row's
            # own state): found live by WS8's fault-injection matrix (boundary (b)) - this node
            # had no reconciler at all, so a crash between the effect committing and the idem
            # key being marked "done" always failed the step (SideEffectUnknown), which tested
            # nothing about the real recovery path real side-effecting nodes (db_write, notify,
            # mcp_write) already have.
            from core.engine.testing_tables import test_effect_exists

            if await test_effect_exists(ctx.run.run_id, config.fingerprint):
                return Done({"ran": True})
            return NotDone()

        result = await ctx.side_effect(
            "_test_effect", config.fingerprint, _write, reconcile=_reconcile
        )
        return StepResult(output=TestEffectOutput(ran=bool(result.get("ran", True))).model_dump())


class TestFailConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retryable: bool = False
    times: int = Field(default=1, ge=0)


class TestFailOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    failed: bool


_fail_counts: dict[str, int] = {}


class TestFailBlock:
    """Fails `config.times` times, then succeeds (AC5): used to assert retry backoff timing. The
    attempt counter is keyed by `ctx.run.run_id` (an in-process dict, since the chaos/integration
    tests that use this run everything in one process rather than spawning real OS worker
    processes)."""

    type = "_test_fail"
    version = 1
    config_schema: builtins.type[BaseModel] = TestFailConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        _test_only()
        assert isinstance(config, TestFailConfig)
        from core.engine.errors import RetryableError

        run_id = ctx.run.run_id
        seen = _fail_counts.get(run_id, 0)
        if seen >= config.times:
            _fail_counts.pop(run_id, None)
            return StepResult(output=TestFailOutput(failed=False).model_dump())
        _fail_counts[run_id] = seen + 1
        if config.retryable:
            raise RetryableError("_test_fail: retryable failure")
        raise NonRetryableError("_test_fail: non-retryable failure", code="test_failure")


class TestSuspendConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(default="test", min_length=1)
    ref: str = Field(default="test_ref", min_length=1)
    timeout: int = Field(default=600, ge=1)


class TestSuspendOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signal: dict[str, Any] = Field(default_factory=dict)


class TestSuspendBlock:
    """Calls `ctx.suspend` once; once resumed (`ctx.signal` set), returns it as output."""

    type = "_test_suspend"
    version = 1
    config_schema: builtins.type[BaseModel] = TestSuspendConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        _test_only()
        assert isinstance(config, TestSuspendConfig)
        if ctx.signal is None:
            await ctx.suspend(config.kind, config.ref, timeout=config.timeout)
        return StepResult(output=TestSuspendOutput(signal=ctx.signal or {}).model_dump())


TEST_BLOCKS: dict[str, type] = {
    "_test_sleep": TestSleepBlock,
    "_test_effect": TestEffectBlock,
    "_test_fail": TestFailBlock,
    "_test_suspend": TestSuspendBlock,
}

_: Block = TestSleepBlock()
_2: Block = TestEffectBlock()
_3: Block = TestFailBlock()
_4: Block = TestSuspendBlock()


# Registration happens unconditionally at import time (R18 says these nodes "register only when
# APP_ENV=test"; gating the registration itself on `get_settings()` at import time is fragile under
# pytest, where fixtures set APP_ENV per test *after* module import/caching has already happened —
# see the implementation note in this spec's "Implemented" section). `internal=True` (R14) already
# keeps them out of `GET /v1/nodes` and `REGISTERED_BLOCK_TYPES`/user workflows in every
# environment, and `_test_only()` inside each `run()` is what actually enforces "only in tests":
# attempting to execute one of these nodes outside `APP_ENV=test` raises immediately.
register_node(
    NodeSpec(
        type="_test_sleep",
        kind="block",
        version=1,
        category="flow",
        display_name="Test sleep",
        description="Test-only: sleeps for a configurable duration.",
        side_effects="none",
        config_model=TestSleepConfig,
        output_model=TestSleepOutput,
        example={"seconds": 0},
        internal=True,
    )
)
register_node(
    NodeSpec(
        type="_test_effect",
        kind="block",
        version=1,
        category="output",
        display_name="Test effect",
        description="Test-only: records one idempotent side effect.",
        side_effects="writes_database",
        config_model=TestEffectConfig,
        output_model=TestEffectOutput,
        example={"fingerprint": "test"},
        internal=True,
    )
)
register_node(
    NodeSpec(
        type="_test_fail",
        kind="block",
        version=1,
        category="flow",
        display_name="Test fail",
        description="Test-only: always fails (retryable or not).",
        side_effects="none",
        config_model=TestFailConfig,
        output_model=TestFailOutput,
        example={"retryable": False},
        internal=True,
    )
)
register_node(
    NodeSpec(
        type="_test_suspend",
        kind="block",
        version=1,
        category="human",
        display_name="Test suspend",
        description="Test-only: suspends once, returns the signal payload once resumed.",
        side_effects="waits_for_human",
        config_model=TestSuspendConfig,
        output_model=TestSuspendOutput,
        example={"kind": "test", "ref": "test_ref", "timeout": 600},
        internal=True,
    )
)
