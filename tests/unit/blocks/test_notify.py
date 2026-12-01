"""The `notify` node: SPEC-010 owns real delivery (still `NodeNotImplemented` in a `live` run);
SPEC-012 R6 adds the practice-mode capture branch this spec is responsible for."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from core.blocks.notify import NotifyBlock, NotifyConfig
from core.engine.errors import NodeNotImplemented


@dataclass
class FakeRunInfo:
    mode: str = "live"


@dataclass
class FakeCtx:
    run: FakeRunInfo


async def test_live_mode_still_raises_node_not_implemented() -> None:
    ctx = FakeCtx(run=FakeRunInfo(mode="live"))
    config = NotifyConfig.model_validate(
        {"channel": "in_app", "title": "Hi", "message": "Followed up on {{ x }}"}
    )
    with pytest.raises(NodeNotImplemented):
        await NotifyBlock().run(ctx, config, {"x": 3})


async def test_practice_mode_captures_in_app_message() -> None:
    ctx = FakeCtx(run=FakeRunInfo(mode="practice"))
    config = NotifyConfig.model_validate(
        {"channel": "in_app", "title": "Follow-ups sent", "message": "Followed up on {{ x }} rows"}
    )
    result = await NotifyBlock().run(ctx, config, {"x": 3})
    assert result.output["delivery_status"] == "captured"
    assert result.output["rendered_message"] == "Followed up on 3 rows"
    assert result.output["channel"] == "in_app"
    assert result.output["recipients"] is None


async def test_practice_mode_captures_email_recipients() -> None:
    ctx = FakeCtx(run=FakeRunInfo(mode="practice"))
    config = NotifyConfig.model_validate(
        {
            "channel": "email",
            "to": ["ops@example.com"],
            "title": "Hi",
            "message": "done",
        }
    )
    result = await NotifyBlock().run(ctx, config, {})
    assert result.output["delivery_status"] == "captured"
    assert result.output["recipients"] == ["ops@example.com"]
