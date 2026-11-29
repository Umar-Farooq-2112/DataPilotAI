"""`kind: jev` adapter (R3): TypeSafe AI's Jev decision model, `decide` only.

**Confirmed** from Vercel's current, dated AI Gateway docs (`gateway: "vercel"`):
`POST https://ai-gateway.vercel.sh/v1/decisions`, bearer auth, the `predicate` question/answer
shape end to end, the response envelope (`answers`, `model`, `usage`, `provider_metadata`).

**Partially inferred, not shown as a literal raw-HTTP example** (see docs/llm/providers/jev.md,
flagged UNCONFIRMED there): the exact `choice`/`score` question and answer field names in the
`/v1/decisions` HTTP body. They are inferred from the AI SDK's analogous `decide()` shapes and
the docs' own `/v1/evaluate` -> `/v1/decisions` migration table (`choices: [{value, description}]`,
`levels: [{label}]`), not confirmed as a literal HTTP example. Verify against a live response
before relying on this in production; a contract test for choice/score is marked `xfail` for this
reason (the `predicate`/boolean path has a full recorded-cassette contract test).

**`gateway: "cloudflare"` is UNCONFIRMED and NOT implemented**: no authoritative, current
Cloudflare Workers AI documentation describing a Jev/TypeSafe AI decision endpoint could be found.
Selecting it raises `ProviderError` with a message pointing at this doc rather than guessing a
request shape.
"""

import json
import time
from dataclasses import dataclass

import httpx

from core.llm_gateway.config import JevConfig
from core.llm_gateway.errors import (
    AuthError,
    InvalidRequest,
    LLMError,
    ProviderError,
    RateLimited,
    Timeout,
    Unavailable,
    UnsupportedCapability,
)
from core.llm_gateway.provider import ModelCapabilities, ProviderHealth
from core.llm_gateway.types import (
    CallContext,
    DecideRequest,
    DecideResponse,
    Decision,
    DecisionQuestion,
    GenerateRequest,
    GenerateResponse,
    Usage,
)

VERCEL_BASE_URL = "https://ai-gateway.vercel.sh"

_QUESTION_TYPE_MAP: dict[str, str] = {"boolean": "predicate", "choice": "choice", "score": "score"}


def _question_payload(question: DecisionQuestion) -> dict[str, object]:
    payload: dict[str, object] = {
        "type": _QUESTION_TYPE_MAP[question.kind],
        "name": question.id,
        "instructions": question.prompt,
    }
    if question.kind == "choice":
        payload["choices"] = [
            {"value": choice, "description": choice} for choice in (question.choices or [])
        ]
    return payload


def _as_float(value: object) -> float | None:
    return float(value) if isinstance(value, float | int) and not isinstance(value, bool) else None


def _as_probabilities(value: object) -> dict[str, float] | None:
    return value if isinstance(value, dict) else None


def _parse_answer(answer: dict[str, object]) -> Decision:
    kind = answer.get("type")
    name = str(answer.get("name", "unknown"))
    if kind == "predicate":
        probability = _as_float(answer.get("probability"))
        choice = "true" if (probability is not None and probability >= 0.5) else "false"
        return Decision(question_id=name, choice=choice, probability=probability)
    if kind == "choice":
        choice_value = answer.get("choice")
        return Decision(
            question_id=name,
            choice=choice_value if isinstance(choice_value, str) else None,
            probabilities=_as_probabilities(answer.get("probabilities")),
        )
    if kind == "score":
        return Decision(
            question_id=name,
            score=_as_float(answer.get("score")),
            probabilities=_as_probabilities(answer.get("probabilities")),
        )
    return Decision(question_id=name)


def _map_http_error(exc: httpx.HTTPStatusError, *, provider: str, model: str) -> LLMError:
    status = exc.response.status_code
    message = f"HTTPStatusError (HTTP {status})"
    if status in (401, 403):
        return AuthError(message, provider=provider, model=model)
    if status == 429:
        retry_after = exc.response.headers.get("retry-after")
        try:
            retry_after_s = float(retry_after) if retry_after is not None else None
        except ValueError:
            retry_after_s = None
        return RateLimited(message, provider=provider, model=model, retry_after_s=retry_after_s)
    if status == 400:
        return InvalidRequest(message, provider=provider, model=model)
    if status >= 500:
        return Unavailable(message, provider=provider, model=model)
    return ProviderError(message, provider=provider, model=model)


@dataclass
class JevProvider:
    name: str
    _gateway: str
    _client: httpx.AsyncClient
    _api_key: str | None

    def capabilities(self, model: str) -> ModelCapabilities:
        return ModelCapabilities(
            generate=False,
            decide=True,
            structured_output="none",
            tool_calling=False,
            streaming=False,
            prompt_caching=False,
            max_context_tokens=32_000,
            max_output_tokens=0,
        )

    async def generate(self, req: GenerateRequest) -> GenerateResponse:
        raise UnsupportedCapability(
            "jev is a decide-only provider", provider=self.name, model=req.model
        )

    async def decide(self, req: DecideRequest) -> DecideResponse:
        if self._gateway == "cloudflare":
            raise ProviderError(
                "gateway=cloudflare is unconfirmed and not implemented; see "
                "docs/llm/providers/jev.md",
                provider=self.name,
                model=req.model,
            )
        start = time.monotonic()
        input_value = req.input if isinstance(req.input, str) else json.dumps(req.input)
        payload = {
            "model": req.model,
            "input": input_value,
            "questions": [_question_payload(q) for q in req.questions],
        }
        headers = {"Authorization": f"Bearer {self._api_key or ''}"}
        try:
            response = await self._client.post(
                "/v1/decisions", json=payload, headers=headers, timeout=req.timeout_s
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise _map_http_error(exc, provider=self.name, model=req.model) from exc
        except httpx.TimeoutException as exc:
            raise Timeout(type(exc).__name__, provider=self.name, model=req.model) from exc
        except httpx.HTTPError as exc:
            raise Unavailable(type(exc).__name__, provider=self.name, model=req.model) from exc
        data = response.json()
        decisions = [_parse_answer(a) for a in data.get("answers", [])]
        usage = data.get("usage") or {}
        return DecideResponse(
            decisions=decisions,
            usage=Usage(
                input_tokens=int(usage.get("input_tokens", 0) or 0),
                output_tokens=int(usage.get("output_tokens", 0) or 0),
            ),
            provider=self.name,
            model=str(data.get("model", req.model)),
            latency_ms=int((time.monotonic() - start) * 1000),
        )

    async def health(self) -> ProviderHealth:
        start = time.monotonic()
        probe = DecideRequest(
            model="typesafe-ai/jev",
            input="health check",
            questions=[
                DecisionQuestion(id="ping", prompt="Is this a health check?", kind="boolean")
            ],
            context=CallContext(tenant_id="system", purpose="health_check"),
        )
        try:
            await self.decide(probe)
            return ProviderHealth(ok=True, latency_ms=int((time.monotonic() - start) * 1000))
        except Exception as exc:  # noqa: BLE001 - health must never raise
            return ProviderHealth(
                ok=False,
                latency_ms=int((time.monotonic() - start) * 1000),
                detail=type(exc).__name__,
            )

    def map_error(self, exc: Exception) -> LLMError:
        if isinstance(exc, httpx.HTTPStatusError):
            return _map_http_error(exc, provider=self.name, model="unknown")
        return ProviderError(type(exc).__name__, provider=self.name, model="unknown")


def build(name: str, config: JevConfig, api_key: str | None) -> JevProvider:
    client = httpx.AsyncClient(base_url=VERCEL_BASE_URL)
    return JevProvider(name=name, _gateway=config.gateway, _client=client, _api_key=api_key)
