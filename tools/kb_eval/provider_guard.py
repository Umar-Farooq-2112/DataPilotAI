"""Fail-closed guard against the incident of 2026-12-07: `--llm-provider fake` only gated
`tools/kb_eval`'s own pre-flight message, never which provider the engine actually calls (that
is `model_routes`, which defaults to real Azure for the "mid" tier per `config/llm.yaml`). A live
run made 30 real calls to Azure before anyone noticed, because nothing checked.

`fetch_analyzer_tier_providers` (in `run.py`, DB-touching) reads each analyzer tier's
position-0 `model_routes.provider_name`; `non_fake_tiers` (here, pure) decides which of those are
not actually `fake`. A run with `--llm-provider fake` must refuse to start - not just warn - if
`non_fake_tiers` returns anything.
"""

from __future__ import annotations

# core.analyzer.meanings uses tier "mid"; core.analyzer.rules.explain uses tier "small".
ANALYZER_TIERS = ("mid", "small")


def non_fake_tiers(routes_by_tier: dict[str, str | None]) -> list[str]:
    """`routes_by_tier` maps tier -> its position-0 route's `provider_name`, or `None`/missing
    if no route is configured for that tier at all (also treated as not-fake - an unconfigured
    tier is not a verified-safe tier)."""
    return [tier for tier in ANALYZER_TIERS if routes_by_tier.get(tier) != "fake"]


__all__ = ["ANALYZER_TIERS", "non_fake_tiers"]
