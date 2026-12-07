"""Unit tests for tools/kb_eval/provider_guard.py.

Added after a real incident: `--llm-provider fake` only gated this tool's own pre-flight
message, never the engine's actual route (`model_routes`, real Azure by default) - a live run
made 30 real calls to Azure before being caught. The fix is fail-closed: before starting a run
with `--llm-provider fake`, verify every analyzer tier's configured route really is the `fake`
provider, and refuse to start otherwise.
"""

from tools.kb_eval.provider_guard import ANALYZER_TIERS, non_fake_tiers


def test_all_tiers_fake_passes() -> None:
    routes = {tier: "fake" for tier in ANALYZER_TIERS}
    assert non_fake_tiers(routes) == []


def test_one_real_tier_is_reported() -> None:
    routes = {"mid": "azure", "small": "fake"}
    assert non_fake_tiers(routes) == ["mid"]


def test_missing_tier_counts_as_not_fake() -> None:
    routes = {"mid": "fake"}  # "small" never configured at all
    assert non_fake_tiers(routes) == ["small"]


def test_empty_routes_reports_every_tier() -> None:
    assert sorted(non_fake_tiers({})) == sorted(ANALYZER_TIERS)
