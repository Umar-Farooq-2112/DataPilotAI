from pathlib import Path

from tools.docs_check import node_provider_coverage as npc

FIXTURES = Path(__file__).parent / "fixtures" / "node_provider"
NODES_DIR = FIXTURES / "nodes"
PROVIDERS_DIR = FIXTURES / "providers"


def test_passes_when_every_registered_type_has_a_doc() -> None:
    assert npc.check(["db_read"], [], NODES_DIR, PROVIDERS_DIR) == []


def test_fails_when_a_block_type_has_no_doc() -> None:
    problems = npc.check(["nonexistent_block"], [], NODES_DIR, PROVIDERS_DIR)
    assert len(problems) == 1
    assert "nonexistent_block" in problems[0]


def test_fails_when_a_provider_kind_has_no_doc() -> None:
    problems = npc.check([], ["nonexistent_provider"], NODES_DIR, PROVIDERS_DIR)
    assert len(problems) == 1
    assert "nonexistent_provider" in problems[0]


def test_empty_registries_pass_vacuously() -> None:
    assert npc.check([], [], NODES_DIR, PROVIDERS_DIR) == []
