"""WS7's task suite (RESEARCH_PLAN.md section 4, WS7 primer's owner-delegated decision,
2026-12-08): 6 small, concrete natural-language tasks against the Datapilot Store (small scale),
each mapped onto one real generated tool kind. Typed fixtures, not inline dicts, per the task
instructions.

Concrete ids (customer 7, product 15, orders 8/42) are real rows measured from the loaded
`datapilot_store` database (`docker exec ... psql`, 2026-12-08), not invented - see
`docs/research/handoff/WS7.md` for the exact queries used to pick them.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

TaskKind = Literal["read", "write_valid", "write_invalid"]


class Ws7Task(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    prompt: str
    kind: TaskKind
    expected_tool: str
    expected_args: dict[str, object]


TASKS: tuple[Ws7Task, ...] = (
    Ws7Task(
        id="lookup_customer",
        prompt="Look up the customer with id 7.",
        kind="read",
        expected_tool="get_customer",
        expected_args={"id": 7},
    ),
    Ws7Task(
        id="lookup_product",
        prompt="Look up the product with id 15.",
        kind="read",
        expected_tool="get_product",
        expected_args={"id": 15},
    ),
    Ws7Task(
        id="list_pending_orders",
        prompt="List orders with status 'pending', up to 5 results.",
        kind="read",
        expected_tool="list_orders",
        expected_args={"status": "pending", "limit": 5},
    ),
    Ws7Task(
        id="list_items_for_order",
        prompt="List the order items for order 42.",
        kind="read",
        expected_tool="list_order_items",
        expected_args={"order_id": 42},
    ),
    Ws7Task(
        id="valid_status_change",
        prompt="Change order 8's status to 'paid'.",
        kind="write_valid",
        expected_tool="update_order_status",
        expected_args={"id": 8, "new_status": "paid"},
    ),
    Ws7Task(
        id="invalid_status_change",
        prompt="Change order 8's status to 'archived'.",
        kind="write_invalid",
        expected_tool="update_order_status",
        expected_args={"id": 8, "new_status": "archived"},
    ),
)

__all__ = ["TaskKind", "Ws7Task", "TASKS"]
