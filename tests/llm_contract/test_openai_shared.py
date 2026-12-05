"""`build_response_format` (shared by `openai`, `azure_openai`, `openai_compatible`) sends whatever
schema it's given under `strict: true` as-is: normalizing a hand-written schema to satisfy strict
mode is the gateway's job (`core.llm_gateway.gateway.ModelGateway.generate`, which uses the same
normalized schema for the post-call validation too - see
`tests/unit/llm_gateway/test_gateway_structured_output.py`), not this adapter's.
"""

import openai

from core.llm_gateway.providers._openai_shared import build_response_format
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart

SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}


def _req(schema: dict[str, object]) -> GenerateRequest:
    return GenerateRequest(
        model="m",
        messages=[Message(role="user", content=[TextPart(text="hi")])],
        response_schema=schema,
        context=CallContext(tenant_id="t", purpose="p"),
    )


def test_build_response_format_sends_the_schema_unchanged_under_strict_mode() -> None:
    result = build_response_format(_req(SCHEMA), structured_output="native")
    assert result == {
        "type": "json_schema",
        "json_schema": {"name": "response", "schema": SCHEMA, "strict": True},
    }


def test_build_response_format_is_not_given_for_emulated_structured_output() -> None:
    result = build_response_format(_req(SCHEMA), structured_output="emulated")
    assert result is openai.NOT_GIVEN
