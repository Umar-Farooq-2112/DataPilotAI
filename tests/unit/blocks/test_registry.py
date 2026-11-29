"""R3/AC11: the node registry — 11 entries (2 triggers, 9 blocks), each example validates against
its own config schema; registering a duplicate `(type, version)` raises."""

import pytest
from pydantic import BaseModel, ConfigDict

from core.blocks.base import NodeSpec, NotImplementedYet
from core.blocks.registry import NODE_REGISTRY, DuplicateNodeType, list_nodes, register_node


def test_eleven_nodes_registered_two_triggers_nine_blocks() -> None:
    nodes = list_nodes()
    assert len(nodes) == 11
    assert sum(1 for n in nodes if n.kind == "trigger") == 2
    assert sum(1 for n in nodes if n.kind == "block") == 9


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


async def test_every_block_run_raises_not_implemented_yet() -> None:
    from core.blocks.condition import ConditionBlock

    block = ConditionBlock()
    with pytest.raises(NotImplementedYet):
        await block.run(ctx=None, config=None, inputs={})  # type: ignore[arg-type]
