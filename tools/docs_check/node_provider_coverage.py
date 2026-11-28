"""Checker 6: every registered block type has docs/workflow/nodes/<type>.md; every registered
provider kind has docs/llm/providers/<kind>.md. Registries are empty in SPEC-001, so this passes
vacuously until blocks/providers are registered (tested here with fixture registries)."""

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
