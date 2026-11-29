"""Checker 6: every registered block type has docs/workflow/nodes/<type>.md; every registered
provider kind has docs/llm/providers/<kind>.md. Registries are empty in SPEC-001, so this passes
vacuously until blocks/providers are registered (tested here with fixture registries).

SPEC-006 (R11) extends this: for every registered node, the doc's generated Config/Outputs tables
(between `<!-- generated:... -->` / `<!-- /generated -->` markers) must match a fresh `make
docs-nodes` generation, and the hand-written sections outside those markers must be non-empty.
"""

from pathlib import Path


def check(
    block_types: list[str],
    provider_kinds: list[str],
    nodes_dir: Path,
    providers_dir: Path,
) -> list[str]:
    problems: list[str] = []
    for block_type in block_types:
        doc = nodes_dir / f"{block_type}.md"
        if not doc.exists():
            problems.append(f"block type `{block_type}` has no doc at {doc}")
    for provider_kind in provider_kinds:
        doc = providers_dir / f"{provider_kind}.md"
        if not doc.exists():
            problems.append(f"provider kind `{provider_kind}` has no doc at {doc}")
    return problems


def check_node_docs_current(nodes_dir: Path) -> list[str]:
    """R11: generated tables are current; hand-written sections are non-empty."""
    from core.blocks.registry import list_nodes
    from tools.docs_gen.nodes import (
        _MARKER_RE,
        generate_config_table,
        generate_outputs_table,
    )

    problems: list[str] = []
    for spec in list_nodes():
        doc = nodes_dir / f"{spec.type}.md"
        if not doc.exists():
            continue  # already reported by `check()` above
        text = doc.read_text(encoding="utf-8")
        config_match = _MARKER_RE["config"].search(text)
        outputs_match = _MARKER_RE["outputs"].search(text)
        if config_match is None or outputs_match is None:
            problems.append(f"{doc} is missing generated:config/outputs markers")
            continue
        if config_match.group(2) != generate_config_table(spec):
            problems.append(f"{doc} Config table is stale; run `make docs-nodes`")
        if outputs_match.group(2) != generate_outputs_table(spec):
            problems.append(f"{doc} Outputs table is stale; run `make docs-nodes`")
        hand_written = (
            text[: config_match.start()]
            + text[config_match.end() : outputs_match.start()]
            + text[outputs_match.end() :]
        )
        # Strip the front matter and headings to see if any hand-written prose remains.
        prose = "\n".join(
            line
            for line in hand_written.splitlines()
            if line.strip() and not line.strip().startswith(("#", "---", "|"))
        )
        if not prose.strip():
            problems.append(f"{doc} has no hand-written content outside the generated tables")
    return problems


if __name__ == "__main__":
    import sys

    from core.blocks.registry import REGISTERED_BLOCK_TYPES
    from core.llm_gateway.registry import REGISTERED_PROVIDER_KINDS

    issues = check(
        REGISTERED_BLOCK_TYPES,
        REGISTERED_PROVIDER_KINDS,
        Path("docs/workflow/nodes"),
        Path("docs/llm/providers"),
    )
    for issue in issues:
        print(issue)
    sys.exit(1 if issues else 0)
