"""The `notify` node (SPEC-010 R5), against a fake `ctx.db`/`ctx.side_effect` (no notification
channel, no database): template rendering (and its failure, AC6), the idempotency fingerprint, and
the `notification_failed` outcome on a delivery failure; plus the practice-mode capture branch
(SPEC-012 R6), which never touches `ctx.db`."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from core.blocks.notify import NotifyBlock, NotifyConfig
from core.engine.errors import NonRetryableError, ValidationFailed


@dataclass
class FakeDb:
    calls: list[dict[str, Any]] = field(default_factory=list)
    result: dict[str, Any] = field(
        default_factory=lambda: {"delivery_status": "sent", "notification_id": "ntf_1", "ok": True}
    )

    async def send_notification(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.result

    async def reconcile_notify(self, side_effect: Any) -> Any:  # pragma: no cover - not exercised
        raise AssertionError("not used in these unit tests")


@dataclass
class FakeRunInfo:
    mode: str = "live"


@dataclass
class FakeCtx:
    db: Any = None
    run: FakeRunInfo = field(default_factory=FakeRunInfo)
    signal: dict[str, Any] | None = None

    async def side_effect(
        self, kind: str, fingerprint: str, fn: Any, *, reconcile: Any = None
    ) -> Any:
        return await fn()


def _in_app_config(**overrides: Any) -> NotifyConfig:
    base = {
        "channel": "in_app",
        "title": "Hi {{ trigger.name }}",
        "message": "Body {{ trigger.n }}",
    }
    base.update(overrides)
    return NotifyConfig.model_validate(base)


async def test_renders_templates_and_sends_in_app() -> None:
    db = FakeDb()
    ctx = FakeCtx(db=db)
    config = _in_app_config()
    result = await NotifyBlock().run(ctx, config, {"trigger": {"name": "Ada", "n": 3}})

    assert result.output == {
        "delivery_status": "sent",
        "notification_id": "ntf_1",
        "channel": None,
        "recipients": None,
        "rendered_title": None,
        "rendered_message": None,
    }
    assert db.calls[0]["title"] == "Hi Ada"
    assert db.calls[0]["message"] == "Body 3"
    assert db.calls[0]["channel_type"] == "in_app"
    assert db.calls[0]["channel_id"] is None
    assert db.calls[0]["to"] is None


async def test_missing_template_path_fails_with_a_clear_error() -> None:
    db = FakeDb()
    ctx = FakeCtx(db=db)
    config = _in_app_config(title="Hi {{ trigger.missing.path }}")
    with pytest.raises(ValidationFailed):
        await NotifyBlock().run(ctx, config, {"trigger": {}})
    assert db.calls == []


async def test_null_path_renders_as_empty_string() -> None:
    db = FakeDb()
    ctx = FakeCtx(db=db)
    config = _in_app_config(message="Value: [{{ trigger.n }}]")
    result = await NotifyBlock().run(ctx, config, {"trigger": {"name": "Ada", "n": None}})
    assert result.output["delivery_status"] == "sent"
    assert db.calls[0]["message"] == "Value: []"


async def test_delivery_failure_raises_notification_failed() -> None:
    db = FakeDb(result={"delivery_status": "failed", "ok": False, "detail": "smtp down"})
    ctx = FakeCtx(db=db)
    config = _in_app_config()
    with pytest.raises(NonRetryableError) as exc_info:
        await NotifyBlock().run(ctx, config, {"trigger": {"name": "Ada", "n": 1}})
    assert exc_info.value.code == "notification_failed"


async def test_fingerprint_is_stable_for_identical_content_and_differs_otherwise() -> None:
    db = FakeDb()
    ctx = FakeCtx(db=db)
    config = _in_app_config()
    inputs = {"trigger": {"name": "Ada", "n": 1}}

    await NotifyBlock().run(ctx, config, inputs)
    await NotifyBlock().run(ctx, config, inputs)
    first_key = db.calls[0]["idem_key"]
    second_key = db.calls[1]["idem_key"]
    assert first_key == second_key

    await NotifyBlock().run(ctx, config, {"trigger": {"name": "Bob", "n": 1}})
    third_key = db.calls[2]["idem_key"]
    assert third_key != first_key


async def test_email_channel_passes_recipients_and_no_channel_id() -> None:
    db = FakeDb()
    ctx = FakeCtx(db=db)
    config = NotifyConfig.model_validate(
        {"channel": "email", "to": ["a@example.com", "b@example.com"], "title": "t", "message": "m"}
    )
    await NotifyBlock().run(ctx, config, {})
    assert db.calls[0]["channel_type"] == "email"
    assert db.calls[0]["channel_id"] is None
    assert db.calls[0]["to"] == ["a@example.com", "b@example.com"]


async def test_webhook_channel_passes_channel_id() -> None:
    db = FakeDb()
    ctx = FakeCtx(db=db)
    config = NotifyConfig.model_validate(
        {
            "channel": "webhook",
            "channel_id": "nch_01ABCDEFGHJKMNPQRSTVWXYZ01",
            "title": "t",
            "message": "m",
        }
    )
    await NotifyBlock().run(ctx, config, {})
    assert db.calls[0]["channel_type"] == "webhook"
    assert db.calls[0]["channel_id"] == "nch_01ABCDEFGHJKMNPQRSTVWXYZ01"
    assert db.calls[0]["to"] is None


# SPEC-012 R6: a practice run never sends; it captures the rendered message instead, and never
# touches `ctx.db` to do it (db is left `None` in these tests to prove that).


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
