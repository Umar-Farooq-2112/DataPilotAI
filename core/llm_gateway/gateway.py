"""`LLMGateway` (R4): routing, fallback, circuit breaker, cache, structured-output repair, budget
and the cost ledger, identically for every provider. See docs/llm/interface.md for the pipeline
and the retry/fallback table this implements exactly.

The gateway depends only on the three protocols in `core.llm_gateway.ports`
(`RouteSource`, `CostLedger`, `CacheBackend`), not on Postgres or Redis directly: production code
wires it to `core.llm_gateway.sql_ports`; `use_fake_gateway()` (`core.llm_gateway.testing`) wires
it to in-memory doubles, so this class and everything that calls it never needs a database.
"""

import asyncio
import json
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, TypeVar

from core.llm_gateway.budget import estimate_tokens
from core.llm_gateway.cache import cache_key
from core.llm_gateway.circuit_breaker import CircuitBreaker
from core.llm_gateway.errors import (
    AuthError,
    BudgetExceeded,
    ContentFiltered,
    ContextLengthExceeded,
    InvalidRequest,
    LLMError,
    ProviderError,
    RateLimited,
    StructuredOutputFailed,
    Timeout,
    Unavailable,
)
from core.llm_gateway.ports import CacheBackend, CostLedger, RouteCandidate, RouteSource
from core.llm_gateway.provider import ModelCapabilities, ModelProvider
from core.llm_gateway.structured_output import (
    NoJSONFound,
    extract_first_json_value,
    instruction_suffix,
    make_strict,
    repair_message,
    validate,
)
from core.llm_gateway.types import (
    CallContext,
    DecideRequest,
    DecideResponse,
    Decision,
    DecisionQuestion,
    GenerateRequest,
    GenerateResponse,
    Message,
    TextPart,
    Tier,
    Usage,
)
from core.observability import metrics
from core.observability.logging import get_logger
from core.observability.tracing import llm_call_span

# Kinds whose adapter sends `response_schema` under OpenAI/Azure "strict" JSON-schema mode
# (`core.llm_gateway.providers._openai_shared.build_response_format`), which requires
# `additionalProperties: false` and every property `required` at every object level - a
# hand-written schema (every one in this codebase predates strict mode) almost never satisfies
# that unassisted, so the gateway normalizes through `make_strict` before it ever reaches the
# adapter. Gated to these three kinds (not Gemini, whose native structured output has no such
# requirement) so a provider that doesn't need the rewrite doesn't get a needlessly widened schema.
_STRICT_JSON_SCHEMA_KINDS = frozenset({"openai", "azure_openai", "openai_compatible"})

logger = get_logger(__name__)

# "the step fails" / "No" fallback in docs/llm/interface.md's error table: these never cause the
# gateway to try the next route, whatever candidates remain.
NO_FALLBACK_ERRORS: tuple[type[LLMError], ...] = (InvalidRequest, ContentFiltered)

REPAIR_RETRIES_MAX = 2
RATE_LIMIT_MAX_RETRIES = 3
RATE_LIMIT_MAX_WAIT_S = 30.0
UNAVAILABLE_BACKOFFS_S = (1.0, 2.0)
PROMPT_TEMPLATE_PATH = Path(__file__).parent / "prompts" / "decide_structured_v1.txt"


class _HasUsage(Protocol):
    usage: Usage


ResultT = TypeVar("ResultT", bound=_HasUsage)


class Clock(Protocol):
    def now(self) -> float: ...


class Sleeper(Protocol):
    async def sleep(self, seconds: float) -> None: ...


@dataclass
class RealClock:
    def now(self) -> float:
        return time.monotonic()


@dataclass
class RealSleeper:
    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


def _decide_schema() -> dict[str, object]:
    return {
        "type": "object",
        "properties": {
            "decisions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "question_id": {"type": "string"},
                        "choice": {"type": ["string", "null"]},
                        "score": {"type": ["number", "null"]},
                    },
                    "required": ["question_id"],
                },
            }
        },
        "required": ["decisions"],
    }


def _load_prompt_template() -> str:
    return PROMPT_TEMPLATE_PATH.read_text(encoding="utf-8")


def _decide_to_generate(req: DecideRequest) -> GenerateRequest:
    input_text = req.input if isinstance(req.input, str) else json.dumps(req.input)
    questions_text = json.dumps([q.model_dump() for q in req.questions])
    schema = _decide_schema()
    prompt = _load_prompt_template().format(
        input=input_text, questions=questions_text, schema=json.dumps(schema)
    )
    return GenerateRequest(
        model=req.model,
        messages=[Message(role="user", content=[TextPart(text=prompt)])],
        response_schema=schema,
        max_output_tokens=2048,
        timeout_s=req.timeout_s,
        context=req.context,
    )


def _decide_response_from_parsed(
    response: GenerateResponse,
    questions: list[DecisionQuestion],
    *,
    provider: str,
    model: str,
) -> DecideResponse:
    parsed = response.parsed or {}
    raw_decisions = parsed.get("decisions", []) if isinstance(parsed, dict) else []
    by_id = {d.get("question_id"): d for d in raw_decisions if isinstance(d, dict)}
    decisions: list[Decision] = []
    for question in questions:
        entry = by_id.get(question.id, {})
        decisions.append(
            Decision(
                question_id=question.id,
                choice=entry.get("choice"),
                score=entry.get("score"),
                probability=None,  # probability is None in structured_generate mode (R4)
                probabilities=None,
            )
        )
    return DecideResponse(
        decisions=decisions,
        usage=response.usage,
        provider=provider,
        model=model,
        latency_ms=response.latency_ms,
    )


@dataclass
class LLMGateway:
    route_source: RouteSource
    cost_ledger: CostLedger
    cache: CacheBackend
    clock: Clock = field(default_factory=RealClock)
    sleeper: Sleeper = field(default_factory=RealSleeper)
    cache_ttl_s: int = 3600
    run_budget_usd: float | None = None
    budget_enforce: bool = False

    _breaker: CircuitBreaker = field(init=False)

    def __post_init__(self) -> None:
        self._breaker = CircuitBreaker(self.clock)

    def invalidate_routes(self, tenant_id: str | None = None) -> None:
        """Called immediately after a route or provider update through the API (R2); routes also
        refresh on their own every 30 seconds (`sql_ports.ROUTE_REFRESH_INTERVAL_S`)."""
        self.route_source.invalidate(tenant_id)

    def _effective_capabilities(
        self, provider: ModelProvider, candidate: RouteCandidate
    ) -> ModelCapabilities:
        caps = provider.capabilities(candidate.model)
        if candidate.capabilities_override:
            data = caps.model_dump()
            data.update(candidate.capabilities_override)
            caps = ModelCapabilities.model_validate(data)
        return caps

    async def _check_budget(
        self, req: GenerateRequest, candidates: list[RouteCandidate], tenant_id: str
    ) -> None:
        if self.run_budget_usd is None or req.context.run_id is None:
            return
        spent = await self.cost_ledger.run_spend_so_far(req.context.run_id)
        estimated_tokens = estimate_tokens(req)
        estimated_cost = 0.0
        if candidates:
            kind = await self.route_source.provider_kind(tenant_id, candidates[0].provider_name)
            if kind is not None:
                estimated_cost = await self.cost_ledger.estimate_cost_usd(
                    provider_kind=kind, model=candidates[0].model, estimated_tokens=estimated_tokens
                )
        projected = spent + estimated_cost
        if projected > self.run_budget_usd:
            logger.warning(
                f"budget_warning run_id={req.context.run_id} projected_usd={projected} "
                f"budget_usd={self.run_budget_usd}"
            )
            if self.budget_enforce:
                raise BudgetExceeded(
                    f"projected spend {projected:.4f} exceeds run budget {self.run_budget_usd:.4f}",
                    provider="gateway",
                    model=req.model or "",
                )

    async def _execute_with_retries(
        self,
        attempt_fn: Callable[[], Awaitable[ResultT]],
        *,
        candidate: RouteCandidate,
        provider_kind: str,
        tenant_id: str,
        run_id: str | None,
        step_id: str | None,
        purpose: str,
    ) -> ResultT:
        rate_limit_retries = 0
        timeout_retries = 0
        unavailable_retries = 0
        provider_error_retries = 0
        while True:
            start = self.clock.now()
            with llm_call_span(provider=candidate.provider_name, model=candidate.model) as span:
                try:
                    result = await attempt_fn()
                except LLMError as exc:
                    latency_ms = int((self.clock.now() - start) * 1000)
                    self._breaker.record_failure(
                        candidate.provider_name, countable=isinstance(exc, Unavailable | Timeout)
                    )
                    usd = await self.cost_ledger.record(
                        tenant_id=tenant_id,
                        provider_kind=provider_kind,
                        provider_name=candidate.provider_name,
                        model=candidate.model,
                        purpose=purpose,
                        tokens_in=0,
                        tokens_out=0,
                        cached_tokens=0,
                        latency_ms=latency_ms,
                        status="error",
                        error_class=type(exc).__name__,
                        run_id=run_id,
                        step_id=step_id,
                    )
                    span.set_attribute("usd", usd)
                    span.record_exception(exc)
                    logger.info(
                        f"llm_attempt provider={candidate.provider_name} model={candidate.model} "
                        f"route_position={candidate.position} outcome=error "
                        f"error_class={type(exc).__name__} latency_ms={latency_ms} usd={usd}"
                    )
                    if isinstance(exc, AuthError):
                        logger.warning(
                            f"configuration_alert provider={candidate.provider_name} "
                            "reason=auth_error"
                        )
                    if isinstance(exc, RateLimited) and rate_limit_retries < RATE_LIMIT_MAX_RETRIES:
                        rate_limit_retries += 1
                        wait = min(exc.retry_after_s or 1.0, RATE_LIMIT_MAX_WAIT_S)
                        await self.sleeper.sleep(wait)
                        continue
                    if isinstance(exc, Timeout) and timeout_retries < 1:
                        timeout_retries += 1
                        continue
                    if isinstance(exc, Unavailable) and unavailable_retries < len(
                        UNAVAILABLE_BACKOFFS_S
                    ):
                        wait = UNAVAILABLE_BACKOFFS_S[unavailable_retries] + random.uniform(0, 0.25)
                        unavailable_retries += 1
                        await self.sleeper.sleep(wait)
                        continue
                    if (
                        isinstance(exc, ProviderError)
                        and not isinstance(exc, RateLimited | Timeout | Unavailable)
                        and provider_error_retries < 1
                    ):
                        provider_error_retries += 1
                        continue
                    raise
                else:
                    latency_ms = int((self.clock.now() - start) * 1000)
                    self._breaker.record_success(candidate.provider_name)
                    usage = result.usage
                    usd = await self.cost_ledger.record(
                        tenant_id=tenant_id,
                        provider_kind=provider_kind,
                        provider_name=candidate.provider_name,
                        model=candidate.model,
                        purpose=purpose,
                        tokens_in=usage.input_tokens,
                        tokens_out=usage.output_tokens,
                        cached_tokens=usage.cached_input_tokens,
                        latency_ms=latency_ms,
                        status="ok",
                        error_class=None,
                        run_id=run_id,
                        step_id=step_id,
                    )
                    span.set_attribute("tokens_in", usage.input_tokens)
                    span.set_attribute("tokens_out", usage.output_tokens)
                    span.set_attribute("usd", usd)
                    logger.info(
                        f"llm_attempt provider={candidate.provider_name} model={candidate.model} "
                        f"route_position={candidate.position} outcome=ok "
                        f"latency_ms={latency_ms} tokens_in={usage.input_tokens} "
                        f"tokens_out={usage.output_tokens} usd={usd}"
                    )
                    return result

    async def _validate_structured(
        self,
        *,
        provider: ModelProvider,
        candidate: RouteCandidate,
        provider_kind: str,
        outgoing: GenerateRequest,
        response: GenerateResponse,
        schema: dict[str, object],
        tenant_id: str,
        context: CallContext,
    ) -> GenerateResponse | None:
        attempts_left = REPAIR_RETRIES_MAX
        current_response = response
        current_outgoing = outgoing
        while True:
            text = current_response.text or ""
            try:
                data = extract_first_json_value(text)
                errors = validate(data, schema)
            except NoJSONFound as exc:
                data = None
                errors = [str(exc)]
            if not errors:
                return current_response.model_copy(update={"parsed": data})
            if attempts_left <= 0:
                # Without this, `StructuredOutputFailed` gives no insight into why validation
                # failed - a real observability gap found end to end while diagnosing a real
                # failure against gpt-5-mini. Text is truncated (never logged in full: it's model
                # output, which can echo back customer data from the prompt).
                logger.warning(
                    f"structured_output_failed provider_kind={provider_kind} "
                    f"model={candidate.model} errors={errors} "
                    f"text_snippet={text[:500]!r}"
                )
                return None
            attempts_left -= 1
            new_messages = [
                *current_outgoing.messages,
                Message(role="assistant", content=[TextPart(text=text)]),
                Message(role="user", content=[TextPart(text=repair_message(errors))]),
            ]
            current_outgoing = current_outgoing.model_copy(update={"messages": new_messages})

            async def _attempt(
                p: ModelProvider = provider, o: GenerateRequest = current_outgoing
            ) -> GenerateResponse:
                return await p.generate(o)

            try:
                current_response = await self._execute_with_retries(
                    _attempt,
                    candidate=candidate,
                    provider_kind=provider_kind,
                    tenant_id=tenant_id,
                    run_id=context.run_id,
                    step_id=context.step_id,
                    purpose=context.purpose,
                )
            except LLMError:
                return None

    async def generate(
        self, tier: Tier, req: GenerateRequest, *, cacheable: bool = False
    ) -> GenerateResponse:
        tenant_id = req.context.tenant_id
        candidates = await self.route_source.candidates(tenant_id, tier)
        if not candidates:
            raise ProviderError(
                f"no routes configured for tier {tier!r}", provider="gateway", model=req.model or ""
            )
        await self._check_budget(req, candidates, tenant_id)

        needs_schema = req.response_schema is not None
        last_error: LLMError | None = None
        previous_provider: str | None = None

        for candidate in sorted(candidates, key=lambda c: c.position):
            if candidate.mode == "decide":
                continue
            if last_error is not None and previous_provider is not None:
                # shortcut: counts every candidate reached after an earlier one failed as a
                # fallback, even if this candidate is then skipped for an unrelated reason (schema/
                # tool/context-length mismatch) rather than itself succeeding; upgrade to only
                # counting on an actual provider.generate() attempt if this over-counts in practice.
                metrics.llm_fallbacks_total.add(
                    1, {"from_provider": previous_provider, "to_provider": candidate.provider_name}
                )
            previous_provider = candidate.provider_name
            provider = await self.route_source.provider(tenant_id, candidate.provider_name)
            if provider is None:
                continue
            provider_kind = await self.route_source.provider_kind(
                tenant_id, candidate.provider_name
            )
            if provider_kind is None:
                continue
            caps = self._effective_capabilities(provider, candidate)
            if needs_schema and caps.structured_output == "none":
                continue
            if req.tools and not caps.tool_calling:
                continue
            if estimate_tokens(req) > caps.max_context_tokens:
                last_error = ContextLengthExceeded(
                    "request exceeds this route's max_context_tokens",
                    provider=candidate.provider_name,
                    model=candidate.model,
                )
                continue
            if not self._breaker.allow(candidate.provider_name):
                continue

            outgoing = req.model_copy(update={"model": candidate.model})
            key = None
            if cacheable:
                key = cache_key(
                    tenant_id=tenant_id,
                    provider=candidate.provider_name,
                    model=candidate.model,
                    req=outgoing,
                )
                cached = await self.cache.get(key)
                if cached is not None:
                    await self.cost_ledger.record(
                        tenant_id=tenant_id,
                        provider_kind=provider_kind,
                        provider_name=candidate.provider_name,
                        model=candidate.model,
                        purpose=f"{req.context.purpose}.cache_hit",
                        tokens_in=0,
                        tokens_out=0,
                        cached_tokens=0,
                        latency_ms=0,
                        status="ok",
                        error_class=None,
                        run_id=req.context.run_id,
                        step_id=req.context.step_id,
                        usd_override=0.0,
                    )
                    return cached

            # The schema actually used to validate the reply (below): for most paths this is just
            # `req.response_schema`, but strict-JSON-schema kinds get the normalized version here
            # too, so the model is never held to a validation schema stricter than what it was
            # actually asked (and forced, by strict mode) to produce.
            validation_schema = req.response_schema
            if needs_schema and caps.structured_output == "emulated":
                assert req.response_schema is not None
                augmented_system = (req.system or "") + instruction_suffix(req.response_schema)
                outgoing = outgoing.model_copy(
                    update={"system": augmented_system, "response_schema": None}
                )
            elif needs_schema and provider_kind in _STRICT_JSON_SCHEMA_KINDS:
                assert req.response_schema is not None
                validation_schema = make_strict(req.response_schema)
                outgoing = outgoing.model_copy(update={"response_schema": validation_schema})

            async def _attempt(
                p: ModelProvider = provider, o: GenerateRequest = outgoing
            ) -> GenerateResponse:
                return await p.generate(o)

            try:
                response = await self._execute_with_retries(
                    _attempt,
                    candidate=candidate,
                    provider_kind=provider_kind,
                    tenant_id=tenant_id,
                    run_id=req.context.run_id,
                    step_id=req.context.step_id,
                    purpose=req.context.purpose,
                )
            except LLMError as exc:
                if isinstance(exc, NO_FALLBACK_ERRORS):
                    raise
                last_error = exc
                continue

            if needs_schema:
                validated = await self._validate_structured(
                    provider=provider,
                    candidate=candidate,
                    provider_kind=provider_kind,
                    outgoing=outgoing,
                    response=response,
                    schema=validation_schema,  # type: ignore[arg-type]
                    tenant_id=tenant_id,
                    context=req.context,
                )
                if validated is None:
                    raise StructuredOutputFailed(
                        "output invalid after repair retries",
                        provider=candidate.provider_name,
                        model=candidate.model,
                    )
                response = validated

            if cacheable and key is not None:
                await self.cache.set(key, response)
            return response

        if last_error is not None:
            raise last_error
        raise ProviderError(
            "no suitable provider available for this request",
            provider="gateway",
            model=req.model or "",
        )

    async def decide(self, req: DecideRequest) -> DecideResponse:
        tenant_id = req.context.tenant_id
        candidates = await self.route_source.candidates(tenant_id, "decide")
        if not candidates:
            raise ProviderError(
                "no routes configured for tier 'decide'", provider="gateway", model=req.model
            )

        last_error: LLMError | None = None
        for candidate in sorted(candidates, key=lambda c: c.position):
            if candidate.mode not in ("decide", "structured_generate"):
                continue
            provider = await self.route_source.provider(tenant_id, candidate.provider_name)
            if provider is None:
                continue
            provider_kind = await self.route_source.provider_kind(
                tenant_id, candidate.provider_name
            )
            if provider_kind is None:
                continue
            caps = self._effective_capabilities(provider, candidate)
            if candidate.mode == "decide" and not caps.decide:
                continue
            if not self._breaker.allow(candidate.provider_name):
                continue

            try:
                if candidate.mode == "decide":
                    outgoing = req.model_copy(update={"model": candidate.model})

                    async def _attempt_decide(
                        p: ModelProvider = provider, o: DecideRequest = outgoing
                    ) -> DecideResponse:
                        return await p.decide(o)

                    result = await self._execute_with_retries(
                        _attempt_decide,
                        candidate=candidate,
                        provider_kind=provider_kind,
                        tenant_id=tenant_id,
                        run_id=req.context.run_id,
                        step_id=req.context.step_id,
                        purpose=req.context.purpose,
                    )
                else:
                    generate_req = _decide_to_generate(
                        req.model_copy(update={"model": candidate.model})
                    )

                    async def _attempt_generate(
                        p: ModelProvider = provider, o: GenerateRequest = generate_req
                    ) -> GenerateResponse:
                        return await p.generate(o)

                    response = await self._execute_with_retries(
                        _attempt_generate,
                        candidate=candidate,
                        provider_kind=provider_kind,
                        tenant_id=tenant_id,
                        run_id=req.context.run_id,
                        step_id=req.context.step_id,
                        purpose=req.context.purpose,
                    )
                    validated = await self._validate_structured(
                        provider=provider,
                        candidate=candidate,
                        provider_kind=provider_kind,
                        outgoing=generate_req,
                        response=response,
                        schema=_decide_schema(),
                        tenant_id=tenant_id,
                        context=req.context,
                    )
                    if validated is None:
                        raise StructuredOutputFailed(
                            "decide output invalid after repair retries",
                            provider=candidate.provider_name,
                            model=candidate.model,
                        )
                    result = _decide_response_from_parsed(
                        validated,
                        req.questions,
                        provider=candidate.provider_name,
                        model=candidate.model,
                    )
            except LLMError as exc:
                if isinstance(exc, NO_FALLBACK_ERRORS):
                    raise
                last_error = exc
                continue
            return result

        if last_error is not None:
            raise last_error
        raise ProviderError(
            "no suitable provider available for this decide request",
            provider="gateway",
            model=req.model,
        )
