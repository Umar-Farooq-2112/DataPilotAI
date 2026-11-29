"""Engine-level errors (R6): what a node's `run` may raise, and what the engine itself raises.

Every error a node raises is translated into exactly one `step_attempts.outcome` / `steps.error`
pair by `core/engine/runner.py`. `RetryableError` and `NonRetryableError` are plain base classes a
node (or `ctx.db`/`ctx.llm`) may raise directly or subclass; `ValidationFailed` and `PolicyBlocked`
are never retried (R3/R6); `StepSuspended` is the suspension primitive (R9); `NodeNotImplemented`
is raised by the three stub nodes (`db_write`, `approval`, `notify`, R14).
"""

from __future__ import annotations

from typing import Any


class EngineError(Exception):
    """Base class for every error this module defines."""

    code: str = "internal_error"


class RetryableError(EngineError):
    """A transient failure: the engine retries with backoff up to `steps.max_attempts` (R6)."""

    code = "retryable_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


class NonRetryableError(EngineError):
    """A permanent failure: the engine fails the step immediately, no retry (R6)."""

    code = "non_retryable_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


class ValidationFailed(NonRetryableError):
    """Raised by a node when its resolved inputs fail validation (e.g. `for_each.items` is not a
    list). Never retried."""

    code = "validation_failed"


class PolicyBlocked(NonRetryableError):
    """Raised when a guardrail blocks the step (e.g. SQL rejected, input too large). Never
    retried."""

    code = "policy_blocked"


class StepSuspended(EngineError):
    """Raised by `ctx.suspend` (R9): not a failure. The engine catches this specially and never
    writes a `failed`/`succeeded` outcome for it; see `runner.py`."""

    code = "suspended"

    def __init__(self, kind: str, ref: str, *, timeout_seconds: int) -> None:
        super().__init__(f"step suspended: {kind} {ref}")
        self.kind = kind
        self.ref = ref
        self.timeout_seconds = timeout_seconds


class NodeNotImplemented(NonRetryableError):
    """Raised by `db_write`, `approval` and `notify` (R14): the run fails with
    `node_not_implemented` and a message naming the spec that implements the node."""

    code = "node_not_implemented"

    def __init__(self, node_type: str, spec: str) -> None:
        super().__init__(f"node {node_type!r} is not implemented until {spec}")
        self.node_type = node_type
        self.spec = spec


class RunLimitExceeded(NonRetryableError):
    """Raised internally when `RUN_MAX_STEPS` or `RUN_MAX_DURATION_SECONDS` is exceeded (R3)."""

    code = "run_limit_exceeded"


class SideEffectUnknown(NonRetryableError):
    """Raised by `ctx.side_effect` when a previous attempt died mid-effect, there is no
    `reconcile`, and the state cannot otherwise be determined (R7)."""

    code = "side_effect_unknown"


def error_payload(exc: BaseException) -> dict[str, Any]:
    """The JSON stored in `steps.error` / `step_attempts.error` for any exception."""
    code = getattr(exc, "code", None) or "internal_error"
    return {"code": code, "message": str(exc), "type": type(exc).__name__}


__all__ = [
    "EngineError",
    "RetryableError",
    "NonRetryableError",
    "ValidationFailed",
    "PolicyBlocked",
    "StepSuspended",
    "NodeNotImplemented",
    "RunLimitExceeded",
    "SideEffectUnknown",
    "error_payload",
]
