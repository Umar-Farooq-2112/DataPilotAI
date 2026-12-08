"""The `fake` provider (R3): no network, used by every other spec's tests plus this one's.

Behavior is entirely scripted: queue a `GenerateResponse`/`DecideResponse`/`ProviderHealth` or an
`LLMError` instance to be raised; calls made with nothing queued fall back to a deterministic
response computed from the request so tests that don't care about the exact text still pass
(and so the cache key tests can rely on identical input producing identical output). Every call is
recorded in `call_log` for assertions.
"""

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Literal

from core.llm_gateway.errors import LLMError, ProviderError
from core.llm_gateway.provider import ModelCapabilities, ProviderHealth
from core.llm_gateway.types import (
    DecideRequest,
    DecideResponse,
    Decision,
    GenerateRequest,
    GenerateResponse,
    Usage,
)

FakeGenerateItem = GenerateResponse | LLMError
FakeDecideItem = DecideResponse | LLMError
FakeHealthItem = ProviderHealth | LLMError


@dataclass
class _QueuedCall[ItemT]:
    item: ItemT
    delay_s: float = 0.0


@dataclass
class CallLogEntry:
    kind: Literal["generate", "decide", "health"]
    request: GenerateRequest | DecideRequest | None


@dataclass
class FakeProvider:
    """`kind: fake`. Construct directly in tests; no config row is required."""

    name: str = "fake"
    _capabilities: ModelCapabilities = field(
        default_factory=lambda: ModelCapabilities(
            generate=True,
            decide=True,
            structured_output="native",
            tool_calling=True,
            streaming=False,
            prompt_caching=False,
            max_context_tokens=200_000,
            max_output_tokens=8192,
        )
    )
    _generate_queue: list[_QueuedCall[FakeGenerateItem]] = field(default_factory=list)
    _decide_queue: list[_QueuedCall[FakeDecideItem]] = field(default_factory=list)
    _health_queue: list[_QueuedCall[FakeHealthItem]] = field(default_factory=list)
    call_log: list[CallLogEntry] = field(default_factory=list)

    def queue_generate(self, item: FakeGenerateItem, *, delay_s: float = 0.0) -> None:
        self._generate_queue.append(_QueuedCall(item, delay_s))

    def queue_decide(self, item: FakeDecideItem, *, delay_s: float = 0.0) -> None:
        self._decide_queue.append(_QueuedCall(item, delay_s))

    def queue_health(self, item: FakeHealthItem, *, delay_s: float = 0.0) -> None:
        self._health_queue.append(_QueuedCall(item, delay_s))

    def set_capabilities(self, capabilities: ModelCapabilities) -> None:
        self._capabilities = capabilities

    def capabilities(self, model: str) -> ModelCapabilities:
        return self._capabilities

    async def generate(self, req: GenerateRequest) -> GenerateResponse:
        self.call_log.append(CallLogEntry("generate", req))
        start = time.monotonic()
        if self._generate_queue:
            queued = self._generate_queue.pop(0)
            if queued.delay_s:
                await asyncio.sleep(queued.delay_s)
            if isinstance(queued.item, LLMError):
                raise queued.item
            return queued.item
        return _deterministic_generate(
            req, latency_ms=int((time.monotonic() - start) * 1000), provider=self.name
        )

    async def decide(self, req: DecideRequest) -> DecideResponse:
        self.call_log.append(CallLogEntry("decide", req))
        start = time.monotonic()
        if self._decide_queue:
            queued = self._decide_queue.pop(0)
            if queued.delay_s:
                await asyncio.sleep(queued.delay_s)
            if isinstance(queued.item, LLMError):
                raise queued.item
            return queued.item
        return _deterministic_decide(
            req, latency_ms=int((time.monotonic() - start) * 1000), provider=self.name
        )

    async def health(self) -> ProviderHealth:
        self.call_log.append(CallLogEntry("health", None))
        if self._health_queue:
            queued = self._health_queue.pop(0)
            if isinstance(queued.item, LLMError):
                raise queued.item
            assert isinstance(queued.item, ProviderHealth)
            return queued.item
        return ProviderHealth(ok=True, latency_ms=0, detail=None)

    def map_error(self, exc: Exception) -> LLMError:
        if isinstance(exc, LLMError):
            return exc
        return ProviderError(str(exc), provider=self.name, model="fake")


def _last_user_text(req: GenerateRequest) -> str:
    for message in reversed(req.messages):
        if message.role == "user":
            for part in message.content:
                if part.type == "text":
                    return part.text
    return ""


def _deterministic_generate(
    req: GenerateRequest, *, latency_ms: int, provider: str = "fake"
) -> GenerateResponse:
    text = _last_user_text(req)
    digest = hashlib.sha256(f"{req.model}:{text}".encode()).hexdigest()[:12]
    if req.response_schema is not None:
        # Adapters never set `parsed` themselves (the gateway extracts and validates it), so the
        # deterministic default returns JSON text a real structured-output pipeline can parse.
        reply = json.dumps(_fill_schema_stub(req.response_schema))
    else:
        reply = f"fake response [{digest}] to: {text[:200]}"
    return GenerateResponse(
        text=reply,
        parsed=None,
        tool_calls=[],
        finish_reason="stop",
        usage=Usage(
            input_tokens=max(1, len(text) // 4),
            output_tokens=max(1, len(reply) // 4),
            cached_input_tokens=0,
            reasoning_tokens=0,
        ),
        provider=provider,
        model=req.model,
        latency_ms=latency_ms,
        provider_request_id=f"fake_{digest}",
    )


def _fill_schema_value(schema: dict[str, object]) -> object:
    """A minimal value satisfying one JSON Schema node, recursing into `object`/`array` (a real
    bug found end to end: the previous flat-only version returned the literal string "fake" for
    any nested object or array property, which fails validation against any real nested schema
    like `kb_meanings`'s - never caught because no schema used by a test before this was nested)."""
    schema_type = schema.get("type")
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return enum[0]
    if schema_type == "object":
        return _fill_schema_stub(schema)
    if schema_type == "array":
        items = schema.get("items")
        return [_fill_schema_value(items)] if isinstance(items, dict) else []
    if schema_type in ("number", "integer"):
        return 0
    if schema_type == "boolean":
        return True
    return "fake"


def _fill_schema_stub(schema: dict[str, object]) -> dict[str, object]:
    """A minimal value satisfying an object JSON Schema's declared properties, recursively."""
    result: dict[str, object] = {}
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for key, prop in properties.items():
            result[key] = _fill_schema_value(prop) if isinstance(prop, dict) else "fake"
    return result


def _deterministic_decide(
    req: DecideRequest, *, latency_ms: int, provider: str = "fake"
) -> DecideResponse:
    decisions: list[Decision] = []
    for question in req.questions:
        if question.kind == "choice":
            choice = (question.choices or ["unknown"])[0]
            decisions.append(Decision(question_id=question.id, choice=choice, probability=1.0))
        elif question.kind == "score":
            decisions.append(Decision(question_id=question.id, score=0.5))
        else:
            decisions.append(Decision(question_id=question.id, choice="true", probability=1.0))
    return DecideResponse(
        decisions=decisions,
        usage=Usage(input_tokens=1, output_tokens=1),
        provider=provider,
        model=req.model,
        latency_ms=latency_ms,
    )


def build(name: str, config: object, api_key: str | None) -> FakeProvider:
    """No config or API key needed (it never calls the network); `config`/`api_key` only exist
    to match every other provider module's `build(name, config, api_key)` signature (R3)."""
    return FakeProvider(name=name)
