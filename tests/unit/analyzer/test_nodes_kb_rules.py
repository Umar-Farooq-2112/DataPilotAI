"""`_explain_rules_tolerantly` (SPEC-008 R7): mirrors the `kb_meanings` partial-failure fix for
rule explanations. Reproduces a real bug (found testing analysis end to end against a live Azure
gpt-5-mini deployment): one rule's one-sentence explanation occasionally exhausts its repair
budget, and that `StructuredOutputFailed` (translated by `ctx.llm` into a `NonRetryableError`)
previously propagated out of `kb_rules` entirely, failing the whole connection's analysis even
though every rule had already been mined correctly and every other rule's explanation succeeded.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from core.analyzer.nodes import _explain_rules_tolerantly, _with_sample_violations
from core.analyzer.rules.models import MinedRule, RuleEvidence
from core.engine.errors import NonRetryableError

_NOW = datetime.now(UTC)


def _rule(table: str) -> MinedRule:
    return MinedRule(
        type="not_null",
        table=table,
        columns=["col"],
        params={},
        soft=False,
        evidence=RuleEvidence(support=100, violations=0, violation_rate=0.0, checked_at=_NOW),
        confidence=1.0,
    )


@dataclass
class FakeLlm:
    fails_for: set[str] = field(default_factory=set)

    async def generate(
        self, tier: str, *, prompt: str, response_schema: Any, max_output_tokens: int, purpose: str
    ) -> dict[str, Any]:
        if any(name in prompt for name in self.fails_for):
            raise NonRetryableError("output invalid after repair retries", code="llm_error")
        return {"output": {"explanation": "a plain-English explanation"}}


async def test_one_rules_explanation_failure_keeps_the_rule_unexplained() -> None:
    good, bad = _rule("good_table"), _rule("bad_table")
    llm = FakeLlm(fails_for={"bad_table"})

    explained = await _explain_rules_tolerantly(llm, [good, bad])

    assert explained[0].explanation == "a plain-English explanation"
    assert explained[1].explanation is None
    assert explained[1].table == "bad_table"  # the rule itself survives, just unexplained


async def test_no_failures_explains_every_rule() -> None:
    rules = [_rule("t1"), _rule("t2")]

    explained = await _explain_rules_tolerantly(FakeLlm(), rules)

    assert all(r.explanation == "a plain-English explanation" for r in explained)


async def test_with_sample_violations_attaches_rows_to_evidence() -> None:
    rule = _rule("orders")
    rows = [{"order_id": 1, "amount": -5}]

    updated = await _with_sample_violations(rule, rows)

    assert updated.evidence.sample_violations == rows
    assert rule.evidence.sample_violations == []  # original is untouched (frozen models)


async def test_with_sample_violations_is_a_noop_for_empty_rows() -> None:
    rule = _rule("orders")

    updated = await _with_sample_violations(rule, [])

    assert updated is rule
