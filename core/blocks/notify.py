"""The `notify` node (R4): sends a message over one channel, discriminated on `channel`. The
notifications module (SPEC-010) implements delivery; this spec only defines the shape. Message and
title are templates (`{{ path }}` substitution only, R6)."""

from __future__ import annotations

import builtins
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.engine.errors import NodeNotImplemented, PolicyBlocked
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


class NotifyBlock:
    type = "notify"
    version = 1
    config_schema: builtins.type[BaseModel] = NotifyConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        assert isinstance(config, NotifyConfig)
        if ctx.run.mode != "practice":
            raise NodeNotImplemented("notify", "SPEC-010")

        variant = config.root
        try:
            title = templates.render(variant.title, inputs)
            message = templates.render(variant.message, inputs)
        except (templates.TemplateError, expressions.ExpressionError) as exc:
            raise PolicyBlocked(
                f"message template failed to render: {exc}", code="validation_failed"
            ) from exc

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


_: Block = NotifyBlock()
