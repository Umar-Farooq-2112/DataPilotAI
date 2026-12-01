"""R3/AC11: the node registry — 11 entries (2 triggers, 9 blocks), each example validates against
its own config schema; registering a duplicate `(type, version)` raises."""

import pytest
from pydantic import BaseModel, ConfigDict

from core.blocks.base import NodeSpec
from core.blocks.registry import NODE_REGISTRY, DuplicateNodeType, list_nodes, register_node


def test_eleven_nodes_registered_two_triggers_nine_blocks() -> None:
    nodes = [n for n in list_nodes() if not n.internal]
    assert len(nodes) == 11
    assert sum(1 for n in nodes if n.kind == "trigger") == 2
    assert sum(1 for n in nodes if n.kind == "block") == 9


def test_internal_test_only_and_analyzer_nodes_also_registered() -> None:
    """SPEC-007 R18 (+1 flagged deviation, `_test_suspend`, needed for AC8): `_test_sleep`/
    `_test_effect`/`_test_fail`/`_test_suspend` are always registered (see the implementation note
    in SPEC-007 on why gating this at import time on APP_ENV is fragile under pytest). SPEC-008 R1
    adds the seven `kb_*` analysis nodes the same way. `internal=True` keeps all of these out of
    the 11 user-visible nodes above."""
    internal = [n for n in list_nodes() if n.internal]
    assert {n.type for n in internal} == {
        "_test_sleep",
        "_test_effect",
        "_test_fail",
        "_test_suspend",
        "kb_snapshot",
        "kb_profile_table",
        "kb_meanings",
        "kb_relationships",
        "kb_rules",
        "kb_trends",
        "kb_persist",
        "_practice_prepare",  # SPEC-012 R6
    }


def test_every_node_example_validates_against_its_own_config_model() -> None:
    for spec in list_nodes():
        spec.config_model.model_validate(spec.example)


def test_every_node_output_model_json_schema_is_generatable() -> None:
    for spec in list_nodes():
        schema = spec.output_model.model_json_schema()
        assert schema["type"] == "object"


def test_registering_a_duplicate_type_version_raises() -> None:
    class DummyConfig(BaseModel):
        model_config = ConfigDict(extra="forbid")

    (existing_type, existing_version), existing_spec = next(iter(NODE_REGISTRY.items()))
    with pytest.raises(DuplicateNodeType):
        register_node(
            NodeSpec(
                type=existing_type,
                kind=existing_spec.kind,
                version=existing_version,
                category=existing_spec.category,
                display_name="dup",
                description="dup",
                side_effects="none",
                config_model=DummyConfig,
                output_model=DummyConfig,
                example={},
            )
        )


async def test_still_stub_blocks_raise_node_not_implemented() -> None:
    """SPEC-007 R14: `notify` stays a stub in a `live` run (SPEC-010 implements real delivery);
    `db_write` and `approval` got their real implementation in SPEC-009 and no longer raise
    `NotImplementedYet` (see `tests/unit/blocks/test_db_write.py` and `test_approval.py` for their
    real behavior). SPEC-012 R6 adds a `practice`-mode capture branch instead of a raise (see
    `tests/unit/blocks/test_notify.py`), so this now needs a `ctx.run.mode` to check."""
    from dataclasses import dataclass

    from core.blocks.notify import NotifyBlock, NotifyConfig
    from core.engine.errors import NodeNotImplemented

    @dataclass
    class _FakeRunInfo:
        mode: str = "live"

    @dataclass
    class _FakeCtx:
        run: _FakeRunInfo

    config = NotifyConfig.model_validate({"channel": "in_app", "title": "x", "message": "y"})
    with pytest.raises(NodeNotImplemented):
        await NotifyBlock().run(_FakeCtx(run=_FakeRunInfo()), config, inputs={})
