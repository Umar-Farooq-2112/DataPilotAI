"""`ctx.llm` (R15): a thin, model-agnostic wrapper over `core/llm_gateway` that `ai_step`/`decide`
call without ever importing `core.llm_gateway` themselves (R14's "must not import core/llm_gateway"
/ the `workflow schema/nodes never talk to a model directly` import-linter contract covers
`core/blocks` too). This module does the translation to/from the gateway's real request/response
types; blocks only ever see plain strings, dicts and lists.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.engine.errors import NonRetryableError, RetryableError
from core.llm_gateway.errors import LLMError
from core.llm_gateway.gateway import LLMGateway
from core.llm_gateway.types import (
    CallContext,
    DecideRequest,
    DecisionQuestion,
    GenerateRequest,
    Message,
    TextPart,
)


@dataclass
class EngineLlmContext:
    gateway: LLMGateway
    tenant_id: str
    run_id: str
    step_id: str

    async def generate(
        self,
        tier: str,
        *,
        prompt: str,
        response_schema: dict[str, Any] | None,
        max_output_tokens: int,
        idempotency_key: str | None = None,
        purpose: str = "ai_step",
    ) -> dict[str, Any]:
        request = GenerateRequest(
            model="",  # filled in by the router
            messages=[Message(role="user", content=[TextPart(text=prompt)])],
            max_output_tokens=max_output_tokens,
            response_schema=response_schema,
            context=CallContext(
                tenant_id=self.tenant_id,
                run_id=self.run_id,
                step_id=self.step_id,
                purpose=purpose,
                idempotency_key=idempotency_key,
            ),
        )
        try:
            response = await self.gateway.generate(tier, request)  # type: ignore[arg-type]
        except LLMError as exc:
            raise self._translate(exc) from exc
        return {
            "output": response.parsed if response.parsed is not None else {"text": response.text},
            "usage": response.usage.model_dump(),
        }

    async def decide(
        self,
        *,
        input: str | dict[str, Any],
        questions: list[dict[str, Any]],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        request = DecideRequest(
            model="",
            input=input,
            questions=[DecisionQuestion.model_validate(q) for q in questions],
            context=CallContext(
                tenant_id=self.tenant_id,
                run_id=self.run_id,
                step_id=self.step_id,
                purpose="decide",
                idempotency_key=idempotency_key,
            ),
        )
        try:
            response = await self.gateway.decide(request)
        except LLMError as exc:
            raise self._translate(exc) from exc
        decisions = {
            d.question_id: {
                "choice": d.choice,
                "score": d.score,
                "probability": d.probability if d.probability is not None else 1.0,
            }
            for d in response.decisions
        }
        return {"decisions": decisions, "usage": response.usage.model_dump()}

    @staticmethod
    def _translate(exc: LLMError) -> Exception:
        if exc.retryable:
            return RetryableError(str(exc), code="llm_unavailable")
        return NonRetryableError(str(exc), code="llm_error")


__all__ = ["EngineLlmContext"]
