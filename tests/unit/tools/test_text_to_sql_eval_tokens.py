"""Regression test for ADR-017: `text_to_sql_eval.py`'s SQL-generation call must give a
reasoning model (gpt-5-mini) enough `max_output_tokens` headroom for hidden reasoning tokens plus
the visible `{"sql": ...}` JSON. The original value (400) was tight enough to truncate the visible
output on longer prompts, causing `StructuredOutputFailed` after repair retries (which reuse the
same cap and so can't recover from a budget-induced truncation) - see ADR-017 and
docs/research/handoff/WS3.md section 11."""

import pytest

from core.llm_gateway.testing import use_fake_gateway
from tools.kb_eval.text_to_sql_eval import SQL_MAX_OUTPUT_TOKENS, _EvalLlmContext


def test_sql_max_output_tokens_has_reasoning_headroom() -> None:
    # The old 400 is the known-bad value this regression guards against; 1200 is ADR-017's fix.
    assert SQL_MAX_OUTPUT_TOKENS >= 1000


@pytest.mark.asyncio
async def test_eval_llm_context_forwards_the_configured_token_budget() -> None:
    handle = use_fake_gateway()
    llm = _EvalLlmContext(gateway=handle.gateway, tenant_id="ten_test")

    await llm.generate(
        "mid",
        prompt="write some sql",
        response_schema={"type": "object", "properties": {"sql": {"type": "string"}}},
        max_output_tokens=SQL_MAX_OUTPUT_TOKENS,
    )

    sent = [e.request for e in handle.fake.call_log if e.kind == "generate"]
    assert sent, "expected at least one generate call to reach the fake provider"
    assert sent[-1].max_output_tokens == SQL_MAX_OUTPUT_TOKENS
