"""SPEC-022: runs and approvals stay reachable in MCP-only mode (an MCP write needing approval
must be decidable); the agent/workflow/suggestion/notification routes stay switched off."""

from apps.api.deps import require_not_mcp_only_mode
from apps.api.routes import agents, approvals, notifications, runs, suggestions, workflows


def _gated(router: object) -> bool:
    return any(d.dependency is require_not_mcp_only_mode for d in router.dependencies)  # type: ignore[attr-defined]


def test_runs_and_approvals_are_not_gated() -> None:
    assert not _gated(runs.router)
    assert not _gated(approvals.router)


def test_other_subsystems_are_still_gated() -> None:
    for module in (agents, workflows, suggestions, notifications):
        assert _gated(module.router), module.__name__
