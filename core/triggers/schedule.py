"""The `schedule` trigger (R4): fires on a cron schedule. Registration and config/output models
only; `core/triggers`'s `register`/`unregister` (the `Trigger` protocol) is implemented in
SPEC-007."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from croniter import croniter
from pydantic import BaseModel, ConfigDict, field_validator

from core.blocks.base import NodeSpec
from core.blocks.registry import register_node

MIN_CRON_INTERVAL_SECONDS = 60


class ScheduleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cron: str
    timezone: str = "UTC"

    @field_validator("cron")
    @classmethod
    def _valid_cron(cls, value: str) -> str:
        parts = value.split()
        if len(parts) != 5:
            raise ValueError("cron must have exactly 5 fields")
        if not croniter.is_valid(value):
            raise ValueError("not a valid cron expression")
        itr = croniter(value, datetime(2026, 1, 1))
        first = itr.get_next(datetime)
        second = itr.get_next(datetime)
        if (second - first).total_seconds() < MIN_CRON_INTERVAL_SECONDS:
            raise ValueError("cron interval must be at least 1 minute")
        return value

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"unknown timezone {value!r}") from exc
        return value


class ScheduleOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheduled_for: datetime


SCHEDULE_EXAMPLE: dict[str, Any] = {"cron": "0 9 * * *", "timezone": "UTC"}

NODE_SPEC = register_node(
    NodeSpec(
        type="schedule",
        kind="trigger",
        version=1,
        category="trigger",
        display_name="Schedule",
        description="Fires the workflow on a cron schedule.",
        side_effects="none",
        config_model=ScheduleConfig,
        output_model=ScheduleOutput,
        example=SCHEDULE_EXAMPLE,
    )
)
