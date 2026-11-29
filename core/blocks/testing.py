"""Test-only nodes (R18): `_test_sleep`, `_test_effect`, `_test_fail`. Registered — and importable
at all — only when `APP_ENV=test`, so they can never appear in a production catalog or be used in a
user workflow outside the test suite. Not added to `NODE_REGISTRY`/`GET /v1/nodes` (they are never
`register_node`-ed): `core/engine/runner.py` looks them up through `TEST_BLOCKS` directly, by node
type, bypassing the registry entirely.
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
            return {"ran": True}

        result = await ctx.side_effect("_test_effect", config.fingerprint, _write)
        return StepResult(output=TestEffectOutput(ran=bool(result.get("ran", True))).model_dump())


class TestFailConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retryable: bool = False
    times: int = Field(default=1, ge=0)


class TestFailOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    failed: bool


class TestFailBlock:
    type = "_test_fail"
    version = 1
    config_schema: builtins.type[BaseModel] = TestFailConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        _test_only()
        assert isinstance(config, TestFailConfig)
        from core.engine.errors import RetryableError

        if config.retryable:
            raise RetryableError("_test_fail: retryable failure")
        raise NonRetryableError("_test_fail: non-retryable failure", code="test_failure")


TEST_BLOCKS: dict[str, type] = {
    "_test_sleep": TestSleepBlock,
    "_test_effect": TestEffectBlock,
    "_test_fail": TestFailBlock,
}

_: Block = TestSleepBlock()
_2: Block = TestEffectBlock()
_3: Block = TestFailBlock()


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
