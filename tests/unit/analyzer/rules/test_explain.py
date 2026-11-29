"""Unit tests for `core/analyzer/rules/explain.py` (SPEC-008 R7): the explanation payload never
includes anything beyond the already-verified structured rule."""

from __future__ import annotations

from datetime import UTC, datetime

from core.analyzer.rules.explain import build_explanation_payload
from core.analyzer.rules.models import MinedRule, RuleEvidence


def _rule() -> MinedRule:
    return MinedRule(
        type="allowed_values",
        table="public.orders",
        columns=["status"],
        params={"values": ["pending", "paid"]},
        soft=False,
        evidence=RuleEvidence(
            support=1000, violations=0, violation_rate=0.0, checked_at=datetime.now(UTC)
        ),
        confidence=0.95,
    )


def test_build_explanation_payload_has_no_raw_sample_data() -> None:
    payload = build_explanation_payload(_rule())
    assert payload["type"] == "allowed_values"
    assert payload["params"] == {"values": ["pending", "paid"]}
    assert "sample_violations" not in payload
    assert set(payload) == {
        "type",
        "table",
        "columns",
        "params",
        "soft",
        "support",
        "violations",
    }
