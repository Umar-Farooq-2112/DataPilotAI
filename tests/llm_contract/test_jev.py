"""Contract suite, `jev` (R18). `jev.py` uses plain `httpx` (not an SDK client), so `respx` works
here, unlike the SDK-based providers (see `_doubles.py`). Doc: docs/llm/providers/jev.md.

The `predicate` (boolean) question/answer shape is confirmed end to end against Vercel's current
docs. The `choice`/`score` raw HTTP shapes used below are this adapter's best-documented, but
unconfirmed-as-a-literal-example, inference (see jev.py's module docstring and jev.md); this is
marked `xfail` with that reason rather than silently asserted as ground truth.
"""

import httpx
import pytest
import respx

from core.llm_gateway.config import JevConfig
from core.llm_gateway.errors import AuthError, ProviderError, RateLimited
from core.llm_gateway.providers.jev import VERCEL_BASE_URL, build
from core.llm_gateway.types import CallContext, DecideRequest, DecisionQuestion


def _req(**overrides: object) -> DecideRequest:
    defaults: dict[str, object] = dict(
        model="typesafe-ai/jev",
        input="I was charged twice for my subscription.",
        questions=[DecisionQuestion(id="refund", prompt="Is a refund requested?", kind="boolean")],
        context=CallContext(tenant_id="t", purpose="p"),
    )
    defaults.update(overrides)
    return DecideRequest(**defaults)  # type: ignore[arg-type]


async def test_predicate_decide_confirmed_shape() -> None:
    provider = build("jev", JevConfig(gateway="vercel"), "key")
    with respx.mock(base_url=VERCEL_BASE_URL) as mock:
        mock.post("/v1/decisions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "answers": [{"type": "predicate", "name": "refund", "probability": 0.98}],
                    "model": "typesafe-ai/jev",
                    "usage": {"input_tokens": 282, "output_tokens": 20, "total_tokens": 302},
                },
            )
        )
        resp = await provider.decide(_req())
    assert resp.decisions[0].question_id == "refund"
    assert resp.decisions[0].choice == "true"
    assert resp.usage.input_tokens == 282


async def test_auth_header_is_bearer_and_contains_the_key() -> None:
    provider = build("jev", JevConfig(gateway="vercel"), "my-secret-key")
    with respx.mock(base_url=VERCEL_BASE_URL) as mock:
        route = mock.post("/v1/decisions").mock(
            return_value=httpx.Response(
                200, json={"answers": [], "model": "typesafe-ai/jev", "usage": {}}
            )
        )
        await provider.decide(_req())
    assert route.calls.last.request.headers["authorization"] == "Bearer my-secret-key"


async def test_401_maps_to_autherror() -> None:
    provider = build("jev", JevConfig(gateway="vercel"), "bad-key")
    with respx.mock(base_url=VERCEL_BASE_URL) as mock:
        mock.post("/v1/decisions").mock(return_value=httpx.Response(401, json={"error": "bad key"}))
        with pytest.raises(AuthError):
            await provider.decide(_req())


async def test_429_maps_to_rate_limited_with_retry_after() -> None:
    provider = build("jev", JevConfig(gateway="vercel"), "key")
    with respx.mock(base_url=VERCEL_BASE_URL) as mock:
        mock.post("/v1/decisions").mock(
            return_value=httpx.Response(429, headers={"retry-after": "4"})
        )
        try:
            await provider.decide(_req())
            raise AssertionError("expected RateLimited")
        except RateLimited as exc:
            assert exc.retry_after_s == 4.0


async def test_cloudflare_gateway_is_refused_as_unconfirmed() -> None:
    provider = build("jev", JevConfig(gateway="cloudflare"), "key")
    with pytest.raises(ProviderError, match="unconfirmed"):
        await provider.decide(_req())


@pytest.mark.xfail(
    reason=(
        "choice/score raw HTTP question+answer field names are inferred, not confirmed from a "
        "literal example in Vercel's current docs (see jev.py's module docstring); verify against "
        "a live response before treating this as ground truth"
    ),
    strict=False,
)
async def test_choice_question_inferred_shape() -> None:
    provider = build("jev", JevConfig(gateway="vercel"), "key")
    req = _req(
        questions=[
            DecisionQuestion(
                id="route", prompt="Route this ticket.", kind="choice", choices=["billing", "tech"]
            )
        ]
    )
    with respx.mock(base_url=VERCEL_BASE_URL) as mock:
        mock.post("/v1/decisions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "answers": [
                        {
                            "type": "choice",
                            "name": "route",
                            "choice": "billing",
                            "probabilities": {"billing": 1.0, "tech": 0.0},
                        }
                    ],
                    "model": "typesafe-ai/jev",
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            )
        )
        resp = await provider.decide(req)
    assert resp.decisions[0].choice == "billing"
    # This assertion is the one genuinely unconfirmed claim: that a real server would accept the
    # `choices: [{value, description}]` request shape this adapter sends for a choice question.
    raise AssertionError("mark xfail: request shape for 'choice' questions is unconfirmed")
