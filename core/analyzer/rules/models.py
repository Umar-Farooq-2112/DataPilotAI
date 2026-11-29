"""Structured parameters for every rule type (SPEC-008 R7), one Pydantic model per type, exactly
as documented in `docs/knowledge-map/rules.md`. A rule is always a structured object, never free
text, so it can be evaluated by code (policy guardrails, SPEC-009) without re-parsing anything an
LLM wrote.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

RuleType = Literal[
    "allowed_values", "range", "unique", "not_null", "status_transition", "column_comparison"
]

ComparisonOp = Literal["<=", "<", ">=", ">", "=="]


class AllowedValuesParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: list[Any] = Field(min_length=1)


class RangeParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min: float | None = None
    max: float | None = None
    min_exclusive: bool = False

    @model_validator(mode="after")
    def _at_least_one_bound(self) -> RangeParams:
        if self.min is None and self.max is None:
            raise ValueError("range rule needs at least one of min/max")
        return self


class UniqueParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columns: list[str] = Field(min_length=1, max_length=2)


class NotNullWhen(BaseModel):
    model_config = ConfigDict(extra="forbid")

    column: str
    in_: list[Any] = Field(alias="in", min_length=1)


class NotNullParams(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    when: NotNullWhen | None = None


class HistorySource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table: str
    entity_column: str
    time_column: str
    from_column: str | None = None
    to_column: str | None = None
    status_column: str | None = None

    @model_validator(mode="after")
    def _has_a_shape(self) -> HistorySource:
        has_from_to = self.from_column is not None and self.to_column is not None
        has_single_status = self.status_column is not None
        if not (has_from_to or has_single_status):
            raise ValueError("history needs either from_column+to_column or status_column")
        return self


class TargetRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table: str
    column: str


class StatusTransitionParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    history: HistorySource
    target: TargetRef
    allowed: list[tuple[str, str]] = Field(min_length=1)


class ColRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table: str
    column: str


class HopRef(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: ColRef = Field(alias="from")
    to: ColRef


class ColumnComparisonParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    left: ColRef
    op: ComparisonOp
    right: ColRef
    via: list[HopRef] = Field(default_factory=list, max_length=2)


_PARAM_MODELS: dict[RuleType, type[BaseModel]] = {
    "allowed_values": AllowedValuesParams,
    "range": RangeParams,
    "unique": UniqueParams,
    "not_null": NotNullParams,
    "status_transition": StatusTransitionParams,
    "column_comparison": ColumnComparisonParams,
}


class InvalidRuleParams(ValueError):
    """Raised by `validate_rule_params` when `params` doesn't match its type's model (R10: an
    edited rule with invalid params returns `422`)."""


def validate_rule_params(rule_type: RuleType, params: dict[str, Any]) -> BaseModel:
    model = _PARAM_MODELS.get(rule_type)
    if model is None:
        raise InvalidRuleParams(f"unknown rule type {rule_type!r}")
    try:
        return model.model_validate(params)
    except Exception as exc:  # pydantic's ValidationError; re-raised with our own type (R10)
        raise InvalidRuleParams(str(exc)) from exc


class RuleEvidence(BaseModel):
    """`evidence` for a rule knowledge item (R7)."""

    model_config = ConfigDict(frozen=True)

    support: int
    violations: int
    violation_rate: float
    sample_violations: list[Any] = Field(default_factory=list, max_length=5)
    checked_at: datetime
    approximate: bool = False


class MinedRule(BaseModel):
    """One rule candidate that passed its miner's thresholds (R7): ready to become a
    `knowledge_items` row of kind `rule` (`body={type, table, columns, params, soft}`,
    `evidence=...`, `confidence=...`)."""

    model_config = ConfigDict(frozen=True)

    type: RuleType
    table: str
    columns: list[str]
    params: dict[str, Any]
    soft: bool
    evidence: RuleEvidence
    confidence: float
    explanation: str | None = None


def confidence_from_evidence(evidence: RuleEvidence) -> float:
    """`confidence = 1 - violation_rate`, scaled by `min(1, support / 1000)` (R7)."""
    base = 1.0 - evidence.violation_rate
    scale = min(1.0, evidence.support / 1000)
    return max(0.0, min(1.0, base * scale))


__all__ = [
    "RuleType",
    "ComparisonOp",
    "AllowedValuesParams",
    "RangeParams",
    "UniqueParams",
    "NotNullWhen",
    "NotNullParams",
    "HistorySource",
    "TargetRef",
    "StatusTransitionParams",
    "ColRef",
    "HopRef",
    "ColumnComparisonParams",
    "InvalidRuleParams",
    "validate_rule_params",
    "RuleEvidence",
    "MinedRule",
    "confidence_from_evidence",
]
