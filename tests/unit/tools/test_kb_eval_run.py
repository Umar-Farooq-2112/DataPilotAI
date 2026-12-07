"""Unit tests for tools/kb_eval/run.py's pure/CLI pieces (SPEC-020 R3/R6) and the provider guard
added after the 2026-12-07 incident (real Azure calls made despite `--llm-provider fake`).

No Postgres, no LLM gateway: `estimate_and_check`'s fake-provider branch, the CLI parsing/
estimate-formula, and the provider-guard wiring in `_amain` (with `fetch_analyzer_tier_providers`
monkeypatched) are exercised directly; `run_and_wait`/`score` themselves need a live engine +
database and are covered by the integration test plan (SPEC-020 test plan), not here.
"""

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest

from tools.kb_eval import run as run_mod
from tools.kb_eval.run import estimate_and_check, parse_args, rough_token_estimate


def test_parse_args_defaults() -> None:
    args = parse_args(["--db", "pagila"])
    assert args.db == "pagila"
    assert args.llm_provider == "fake"
    assert args.confirm is False
    assert args.connection_id is None


def test_parse_args_rejects_unknown_provider() -> None:
    with pytest.raises(SystemExit):
        parse_args(["--db", "pagila", "--llm-provider", "anthropic"])


def test_rough_token_estimate_scales_with_table_count() -> None:
    assert rough_token_estimate(1) == 600 + 2048
    assert rough_token_estimate(20) == 20 * (600 + 2048)


def test_estimate_and_check_fake_provider_always_proceeds() -> None:
    args = parse_args(["--db", "pagila", "--llm-provider", "fake"])
    proceeds = asyncio.run(estimate_and_check(args))
    assert proceeds is True


@dataclass
class _FakeRun:
    id: str
    status: str


def test_amain_refuses_to_start_when_a_tier_is_not_actually_fake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The incident this guards against: --llm-provider fake must not be trusted at face value -
    it must verify model_routes and refuse to start_analysis if any analyzer tier is real."""
    args = parse_args(
        [
            "--db",
            "pagila",
            "--connection-id",
            "conn_x",
            "--tenant-id",
            "ten_x",
            "--llm-provider",
            "fake",
        ]
    )

    async def fake_fetch(session_factory: Any, tenant_id: str) -> dict[str, str | None]:
        return {"mid": "azure", "small": "fake"}

    called_run_and_wait = False

    async def fake_run_and_wait(_args: Any) -> _FakeRun:
        nonlocal called_run_and_wait
        called_run_and_wait = True
        return _FakeRun(id="run_x", status="succeeded")

    monkeypatch.setattr(run_mod, "fetch_analyzer_tier_providers", fake_fetch)
    monkeypatch.setattr(run_mod, "run_and_wait", fake_run_and_wait)

    exit_code = asyncio.run(run_mod._amain(args))

    assert exit_code == 1
    assert called_run_and_wait is False


def test_amain_proceeds_when_every_tier_is_fake(monkeypatch: pytest.MonkeyPatch) -> None:
    args = parse_args(
        [
            "--db",
            "pagila",
            "--connection-id",
            "conn_x",
            "--tenant-id",
            "ten_x",
            "--llm-provider",
            "fake",
        ]
    )

    async def fake_fetch(session_factory: Any, tenant_id: str) -> dict[str, str | None]:
        return {"mid": "fake", "small": "fake"}

    async def fake_run_and_wait(_args: Any) -> _FakeRun:
        return _FakeRun(id="run_x", status="succeeded")

    async def fake_score(_args: Any, _run: _FakeRun) -> dict[str, Any]:
        return {"ok": True}

    monkeypatch.setattr(run_mod, "fetch_analyzer_tier_providers", fake_fetch)
    monkeypatch.setattr(run_mod, "run_and_wait", fake_run_and_wait)
    monkeypatch.setattr(run_mod, "score", fake_score)

    exit_code = asyncio.run(run_mod._amain(args))

    assert exit_code == 0
