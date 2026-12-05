"""`core.engine.runner._block_instance` dispatch (no database needed).

Reproduces a real bug (found testing SPEC-008's analysis pipeline end to end): every `kb_*`
node registers a `NodeSpec` (`core/analyzer/nodes.py`, via `register_node`), so `build_graph`
accepted them, but `_block_instance`'s separate, hand-maintained dispatch table never listed
them -- the first node of every analysis run (`kb_snapshot`) raised a bare `KeyError` that
`execute_claimed_step` didn't catch (it only wraps `block.run(...)`, not the
`_block_instance(...)` call that builds `block`), leaving the step stuck "running" forever as
the worker silently re-crashed and re-claimed it every lease interval.
"""

import pytest

from core.analyzer.nodes import (
    KbMeaningsBlock,
    KbPersistBlock,
    KbProfileTableBlock,
    KbRelationshipsBlock,
    KbRulesBlock,
    KbSnapshotBlock,
    KbTrendsBlock,
)
from core.engine.runner import _block_instance


@pytest.mark.parametrize(
    ("node_type", "expected_cls"),
    [
        ("kb_snapshot", KbSnapshotBlock),
        ("kb_profile_table", KbProfileTableBlock),
        ("kb_meanings", KbMeaningsBlock),
        ("kb_relationships", KbRelationshipsBlock),
        ("kb_rules", KbRulesBlock),
        ("kb_trends", KbTrendsBlock),
        ("kb_persist", KbPersistBlock),
    ],
)
def test_block_instance_resolves_every_analysis_node_type(
    node_type: str, expected_cls: type
) -> None:
    assert isinstance(_block_instance(node_type), expected_cls)


def test_block_instance_raises_key_error_for_an_unregistered_type() -> None:
    """`execute_claimed_step` relies on this raising `KeyError` (not some other exception) so it
    can catch it and fail the step cleanly instead of crashing the worker loop."""
    with pytest.raises(KeyError):
        _block_instance("not_a_real_node_type")
