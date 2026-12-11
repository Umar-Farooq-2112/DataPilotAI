"""Pure pieces of the undo service (SPEC-009 R8): the UPDATE SET-clause builder and the plan
dataclass's totals. The DB-touching `get_undo_plan`/`apply_undo` are covered at the integration
level (testcontainers), same as `preview_write`/`apply_write`."""

from __future__ import annotations

from core.undo.service import UndoPlan, _set_clause


def test_set_clause_excludes_primary_key_columns() -> None:
    clause = _set_clause(["order_id", "status", "amount"], {"order_id"})
    assert clause == '"status" = b."status", "amount" = b."amount"'


def test_set_clause_empty_when_only_pk_columns() -> None:
    assert _set_clause(["order_id"], {"order_id"}) == ""


def test_undo_plan_total() -> None:
    plan = UndoPlan(step_id="stp_1", none=2, undone=3, conflict=1)
    assert plan.total == 6
