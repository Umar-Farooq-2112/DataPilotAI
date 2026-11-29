"""The normalized request/response types every provider adapter speaks (R1).

These mirror docs/llm/interface.md exactly. Blocks and the gateway only ever see these types;
a provider adapter's job is to translate to and from its own SDK's shapes.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

Tier = Literal["small", "mid", "top"]


class TextPart(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ToolCallPart(BaseModel):
    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    arguments: dict[str, Any]


class ToolResultPart(BaseModel):
    type: Literal["tool_result"] = "tool_result"
    tool_call_id: str
    content: str
    is_error: bool = False


class Message(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: list[TextPart | ToolCallPart | ToolResultPart]


class ToolSpec(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema


class CallContext(BaseModel):
    """Attached to every call: tracing and the cost ledger."""

    tenant_id: str
    run_id: str | None = None
    step_id: str | None = None
    purpose: str  # "ai_step", "analyzer.describe_table", "builder.workflow"
    idempotency_key: str | None = None


class GenerateRequest(BaseModel):
    model: str  # provider-specific id, filled in by the router
    messages: list[Message]
    system: str | None = None
    temperature: float | None = None
    max_output_tokens: int = 1024
    response_schema: dict[str, Any] | None = None  # JSON Schema for structured output
    tools: list[ToolSpec] = Field(default_factory=list)
    tool_choice: Literal["auto", "none", "required"] = "auto"
    stop: list[str] = Field(default_factory=list)
    timeout_s: float = 60.0
    context: CallContext


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0


class GenerateResponse(BaseModel):
    text: str | None
    parsed: dict[str, Any] | None = None  # set only when response_schema was given AND validated
    tool_calls: list[ToolCallPart] = Field(default_factory=list)
    finish_reason: Literal["stop", "length", "tool_calls", "content_filter", "error"]
    usage: Usage
    provider: str
    model: str
    latency_ms: int
    provider_request_id: str | None = None


class DecisionQuestion(BaseModel):
    id: str
    prompt: str
    kind: Literal["choice", "score", "boolean"]
    choices: list[str] | None = None  # required when kind == "choice"


class DecideRequest(BaseModel):
    model: str
    input: str | dict[str, Any]  # text or JSON to judge
    questions: list[DecisionQuestion]  # one or many per call
    timeout_s: float = 10.0
    context: CallContext


class Decision(BaseModel):
    question_id: str
    choice: str | None = None
    score: float | None = None
    probability: float | None = None  # probability of the chosen answer, when available
    probabilities: dict[str, float] | None = None


class DecideResponse(BaseModel):
    decisions: list[Decision]
    usage: Usage
    provider: str
    model: str
    latency_ms: int
