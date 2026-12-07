"""Unit tests for `apply_auto_apply_writes_override` (the `auto_apply_writes` setting): an
"approve" policy decision auto-applies when the flag is set, but "block"/"allow" are untouched."""

from __future__ import annotations

from core.engine.dbcontext import apply_auto_apply_writes_override
from core.policy.models import Decision, Reason


def test_approve_becomes_allow_when_auto_apply_writes_is_set() -> None:
    decision = Decision(
        result="approve", reasons=(Reason(rule="RowLimit", code="row_limit_approve", message="x"),)
    )
    overridden = apply_auto_apply_writes_override(decision, True)
    assert overridden.result == "allow"
    assert overridden.reasons == decision.reasons  # kept for the audit log


def test_approve_is_unchanged_when_auto_apply_writes_is_off() -> None:
    decision = Decision(result="approve")
    assert apply_auto_apply_writes_override(decision, False).result == "approve"


def test_block_is_never_overridden() -> None:
    decision = Decision(result="block")
    assert apply_auto_apply_writes_override(decision, True).result == "block"


def test_allow_is_unchanged() -> None:
    decision = Decision(result="allow")
    assert apply_auto_apply_writes_override(decision, True).result == "allow"
