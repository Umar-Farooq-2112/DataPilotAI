"""The `notify` node (SPEC-010 R5): sends a message over one channel, discriminated on `channel`.
Message and title are templates (`{{ path }}` substitution only, SPEC-006 R6). The idempotency key
is built from the channel, recipient/channel id and rendered content (R5); the actual send and the
history row both go through `ctx.db` (`core/engine/dbcontext.py`'s `send_notification`/
`reconcile_notify`, which call into `core/notifications/service.py`) so this node never touches a
channel or the network directly, matching every other node in this package."""

from __future__ import annotations

import builtins
import hashlib
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.engine.errors import NonRetryableError, ValidationFailed
from core.workflows import expressions, templates

# A light syntax check, not a full RFC 5322 validator: `pydantic[email]` (the `email-validator`
# package) would do this properly, but adding it as a new dependency was denied by the permission
# system and the spec pre-approved only `croniter` and `hypothesis`.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
EmailStr = Annotated[str, Field(pattern=EMAIL_PATTERN)]


class InAppNotify(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: Literal["in_app"]
    title: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=4_000)


class EmailNotify(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: Literal["email"]
    to: list[EmailStr] = Field(min_length=1, max_length=20)
    title: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=4_000)


class WebhookNotify(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: Literal["webhook"]
    channel_id: str = Field(pattern=r"^nch_[A-Za-z0-9]+$")
    title: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=4_000)


_NotifyVariant = Annotated[
    InAppNotify | EmailNotify | WebhookNotify, Field(discriminator="channel")
]


class NotifyConfig(RootModel[_NotifyVariant]):
    """A discriminated union on `channel`, exposed as a single config model so the node registry
    can register one `(type, version)` entry. `.root` holds the parsed variant."""


class NotifyOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # "captured" (SPEC-012 R6): a practice run never sends; it records the rendered message
    # instead and reports this status so the practice report's "Messages" section (R7) can find it.
    delivery_status: Literal["sent", "queued", "failed", "captured"]
    notification_id: str | None = None
    channel: str | None = None
    recipients: list[str] | None = None
    rendered_title: str | None = None
    rendered_message: str | None = None


NOTIFY_EXAMPLE: dict[str, Any] = {
    "channel": "in_app",
    "title": "Follow-ups sent",
    "message": "Followed up on {{ find.row_count }} orders",
}

NODE_SPEC = register_node(
    NodeSpec(
        type="notify",
        kind="block",
        version=1,
        category="output",
        display_name="Notify",
        description="Sends a message over in-app, email or webhook.",
        side_effects="sends_notification",
        config_model=NotifyConfig,
        output_model=NotifyOutput,
        example=NOTIFY_EXAMPLE,
    )
)


def _fingerprint(*, channel: str, recipient_key: str, title: str, message: str) -> str:
    """R5: `channel + recipient/channel id + rendered title + rendered message hash`."""
    message_hash = hashlib.sha256(message.encode("utf-8")).hexdigest()
    raw = "|".join([channel, recipient_key, title, message_hash])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class NotifyBlock:
    type = "notify"
    version = 1
    config_schema: builtins.type[BaseModel] = NotifyConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        assert isinstance(config, NotifyConfig)
        variant = config.root

        try:
            title = templates.render(variant.title, inputs)
            message = templates.render(variant.message, inputs)
        except (templates.TemplateError, expressions.ExpressionError) as exc:
            raise ValidationFailed(f"notify template failed to render: {exc}") from exc

        # A practice run never sends; it records the rendered message instead (SPEC-012 R6) so
        # the practice report's "Messages" section can find it.
        if ctx.run.mode == "practice":
            recipients: list[str] | None = None
            if isinstance(variant, EmailNotify):
                recipients = list(variant.to)
            elif isinstance(variant, WebhookNotify):
                recipients = [variant.channel_id]
            output = NotifyOutput(
                delivery_status="captured",
                channel=variant.channel,
                recipients=recipients,
                rendered_title=title,
                rendered_message=message,
            )
            return StepResult(output=output.model_dump())

        channel_id: str | None = None
        to: list[str] | None = None
        if isinstance(variant, EmailNotify):
            recipient_key = ",".join(sorted(variant.to))
            to = list(variant.to)
        elif isinstance(variant, WebhookNotify):
            recipient_key = variant.channel_id
            channel_id = variant.channel_id
        else:
            recipient_key = ""

        fingerprint = _fingerprint(
            channel=variant.channel, recipient_key=recipient_key, title=title, message=message
        )

        async def fn() -> Any:
            return await ctx.db.send_notification(
                channel_type=variant.channel,
                channel_id=channel_id,
                to=to,
                title=title,
                message=message,
                idem_key=fingerprint,
            )

        async def reconcile(side_effect: Any) -> Any:
            return await ctx.db.reconcile_notify(side_effect)

        result = await ctx.side_effect("notify", fingerprint, fn, reconcile=reconcile)

        if not result.get("ok", True):
            raise NonRetryableError(
                str(result.get("detail") or "notification delivery failed"),
                code="notification_failed",
            )

        output = NotifyOutput(
            delivery_status=result["delivery_status"], notification_id=result.get("notification_id")
        )
        return StepResult(output=output.model_dump())


_: Block = NotifyBlock()
