"""Unit tests for the pure scoring/schema-shaping logic in tools/kb_eval/ws7_tool_ablation.py - no
Postgres or LLM gateway involved. The `write_invalid` branch of `_score` was debugged through
several iterations (an empty-call "no tool chosen" case initially scored as a hardcoded failure
even though it's a correct outcome) - this pins down the behavior that fix depends on.
"""

from tools.kb_eval.ws7_fixtures import Ws7Task
from tools.kb_eval.ws7_tool_ablation import _enrich_for_arm_b, _score, _strip_for_arm_a

_INVALID_TASK = Ws7Task(
    id="t", prompt="p", kind="write_invalid",
    expected_tool="update_order_status", expected_args={"id": 8, "new_status": "archived"},
)
_VALID_TASK = Ws7Task(
    id="t2", prompt="p2", kind="write_valid",
    expected_tool="update_order_status", expected_args={"id": 8, "new_status": "paid"},
)
_READ_TASK = Ws7Task(
    id="t3", prompt="p3", kind="read", expected_tool="get_customer", expected_args={"id": 7},
)


def test_invalid_write_blocked_by_schema_is_success() -> None:
    success, let_through = _score(
        _INVALID_TASK, "update_order_status", {"id": "8", "new_status": "archived"},
        "invalid_arguments",
    )
    assert success is True
    assert let_through is False


def test_invalid_write_reaching_pending_approval_is_let_through() -> None:
    success, let_through = _score(
        _INVALID_TASK, "update_order_status", {"id": "8", "new_status": "archived"},
        "pending_approval",
    )
    assert success is False
    assert let_through is True


def test_invalid_write_no_tool_call_is_success_not_a_hardcoded_failure() -> None:
    """The model refusing to call any tool at all can never let a bad write through - this must
    score the same way a schema-level rejection does, not as an automatic failure."""
    success, let_through = _score(_INVALID_TASK, "", {}, "no_tool_call")
    assert success is True
    assert let_through is False


def test_valid_write_needs_right_tool_args_and_pending_approval() -> None:
    success, _ = _score(
        _VALID_TASK, "update_order_status", {"id": "8", "new_status": "paid"}, "pending_approval"
    )
    assert success is True

    wrong_args, _ = _score(
        _VALID_TASK, "update_order_status", {"id": "9", "new_status": "paid"}, "pending_approval"
    )
    assert wrong_args is False


def test_read_task_compares_args_as_strings_so_int_vs_str_id_both_match() -> None:
    success, _ = _score(_READ_TASK, "get_customer", {"id": "7"}, "ok")
    assert success is True

    success_int, _ = _score(_READ_TASK, "get_customer", {"id": 7}, "ok")
    assert success_int is True

    wrong_id, _ = _score(_READ_TASK, "get_customer", {"id": "8"}, "ok")
    assert wrong_id is False


def test_strip_for_arm_a_drops_description_and_enum_keeps_bare_type_info() -> None:
    properties = {
        "id": {"type": "string", "maxLength": 255, "description": "the id"},
        "new_status": {"enum": ["a", "b"], "description": "status"},
    }
    stripped = _strip_for_arm_a(properties)
    assert stripped["id"] == {"type": "string", "maxLength": 255}
    assert stripped["new_status"] == {}


def test_enrich_for_arm_b_adds_column_description_when_known() -> None:
    from core.builder.knowledge_map import ColumnMeaning, KnowledgeMap

    km = KnowledgeMap(
        connection_id="conn_1",
        snapshot_id=None,
        columns={
            "public.customers": [
                ColumnMeaning(
                    table="public.customers", column="id", description="customer id",
                    semantic_type="id", pii=False, confidence=0.9,
                )
            ]
        },
    )
    enriched = _enrich_for_arm_b(km, "public.customers", {"id": {"type": "string"}})
    assert enriched["id"]["description"] == "customer id"
