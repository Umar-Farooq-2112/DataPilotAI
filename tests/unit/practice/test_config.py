"""Unit tests for `core.practice.config` (R6): reading `limit_items`/`llm_mode` back out of the
spliced `_practice_prepare` node's config, with no database needed."""

from dataclasses import dataclass, field
from typing import Any

from core.practice.config import practice_limit_items, practice_llm_mode


@dataclass
class _FakeRun:
    mode: str
    definition: dict[str, Any] = field(default_factory=dict)


def _definition_with_prepare(**config: Any) -> dict[str, Any]:
    return {"nodes": [{"id": "practice_prepare", "type": "_practice_prepare", "config": config}]}


def test_limit_items_absent_by_default() -> None:
    run = _FakeRun(mode="practice", definition=_definition_with_prepare())
    assert practice_limit_items(run) is None


def test_limit_items_read_back() -> None:
    run = _FakeRun(mode="practice", definition=_definition_with_prepare(limit_items=10))
    assert practice_limit_items(run) == 10


def test_limit_items_none_for_a_live_run_with_no_prepare_node() -> None:
    run = _FakeRun(mode="live", definition={"nodes": []})
    assert practice_limit_items(run) is None


def test_llm_mode_defaults_to_real() -> None:
    run = _FakeRun(mode="live", definition={"nodes": []})
    assert practice_llm_mode(run) == "real"


def test_llm_mode_read_back() -> None:
    run = _FakeRun(mode="practice", definition=_definition_with_prepare(llm_mode="fake"))
    assert practice_llm_mode(run) == "fake"
