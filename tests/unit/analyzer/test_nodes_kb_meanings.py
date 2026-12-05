"""`KbMeaningsBlock` partial-failure resilience (SPEC-008 R5).

Reproduces a real bug (found testing analysis end to end against a live Azure gpt-5-mini
deployment): an LLM is not perfectly reliable, especially on a wide table, so
`infer_table_meanings` occasionally exhausts its repair budget for exactly one table out of many -
previously that `StructuredOutputFailed` (translated by `ctx.llm` into a `NonRetryableError`)
propagated out of the whole step, failing the *entire connection's* analysis even though every
other table's meanings call had already succeeded.
"""

from dataclasses import dataclass, field
from typing import Any

from core.analyzer.nodes import KbMeaningsBlock, KbMeaningsConfig
from core.connectors.base import ColumnSnapshot, TableSnapshot
from core.engine.errors import NonRetryableError


def _table(name: str) -> dict[str, Any]:
    snapshot = TableSnapshot(
        schema_name="public",
        name=name,
        kind="table",
        columns=(
            ColumnSnapshot(
                name="id",
                data_type="integer",
                nullable=False,
                has_default=False,
                is_identity=True,
                is_generated=False,
            ),
        ),
    )
    return snapshot.model_dump(mode="json")


def _profile(name: str) -> dict[str, Any]:
    return {
        "table": name,
        "estimated_rows": 10,
        "approximate": False,
        "columns": [
            {
                "name": "id",
                "kind": "numeric",
                "null_rate": 0.0,
                "distinct_count": 10,
                "distinct_count_approximate": False,
            }
        ],
        "candidate_timestamp_column": None,
        "candidate_status_columns": [],
        "candidate_money_columns": [],
    }


@dataclass
class FakeRun:
    trigger_payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class FakeLlm:
    """Succeeds for every table except those named in `fails_for`."""

    fails_for: set[str] = field(default_factory=set)

    async def generate(
        self, tier: str, *, prompt: str, response_schema: Any, max_output_tokens: int, purpose: str
    ) -> dict[str, Any]:
        if any(name in prompt for name in self.fails_for):
            raise NonRetryableError("output invalid after repair retries", code="llm_error")
        return {
            "output": {
                "table": {
                    "description": "d",
                    "entity": "e",
                    "role": "fact",
                    "grain": "g",
                    "confidence": 0.9,
                },
                "columns": [
                    {
                        "name": "id",
                        "description": "d",
                        "semantic_type": "id",
                        "pii": False,
                        "confidence": 0.9,
                    }
                ],
            }
        }


@dataclass
class FakeCtx:
    llm: Any
    run: Any = field(default_factory=FakeRun)
    db: Any = None


async def test_one_tables_llm_failure_does_not_fail_the_whole_step() -> None:
    ctx = FakeCtx(llm=FakeLlm(fails_for={"bad_table"}))
    inputs = {
        "profile_loop": {
            "results": [
                {"table": _table("good_table"), "profile": _profile("good_table")},
                {"table": _table("bad_table"), "profile": _profile("bad_table")},
            ]
        }
    }

    result = await KbMeaningsBlock().run(ctx, KbMeaningsConfig(), inputs)  # type: ignore[arg-type]

    assert [m["table"] for m in result.output["meanings"]] == ["public.good_table"]
    assert result.output["failed"] == [
        {"table": "public.bad_table", "error": "output invalid after repair retries"}
    ]


async def test_no_failures_leaves_failed_list_empty() -> None:
    ctx = FakeCtx(llm=FakeLlm())
    inputs = {"profile_loop": {"results": [{"table": _table("t"), "profile": _profile("t")}]}}

    result = await KbMeaningsBlock().run(ctx, KbMeaningsConfig(), inputs)  # type: ignore[arg-type]

    assert len(result.output["meanings"]) == 1
    assert result.output["failed"] == []
