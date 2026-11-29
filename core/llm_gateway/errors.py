"""The error taxonomy every adapter's `map_error` converts SDK/HTTP errors into (R1).

An adapter never raises a raw SDK exception; it always raises one of these. Messages are
sanitized: no API keys, no prompt or completion text. See docs/llm/interface.md for the retry
and fallback table these drive.
"""


class LLMError(Exception):
    """Base class for every normalized LLM error."""

    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model: str,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.model = model
        self.retry_after_s = retry_after_s


class RateLimited(LLMError):
    """HTTP 429 or a rate-limit error; may carry `retry_after_s`."""

    retryable = True


class Timeout(LLMError):
    """No response within `timeout_s`."""

    retryable = True


class Unavailable(LLMError):
    """5xx, connection error, or outage."""

    retryable = True


class AuthError(LLMError):
    """Invalid or missing key, or no access to the requested model."""

    retryable = False


class InvalidRequest(LLMError):
    """Bad parameters (HTTP 400): a bug in our own request."""

    retryable = False


class ContextLengthExceeded(LLMError):
    """Input too large for the model's context window."""

    retryable = False


class ContentFiltered(LLMError):
    """The provider's safety filter blocked the call."""

    retryable = False


class UnsupportedCapability(LLMError):
    """The model lacks a requested capability (schema, tools, decide, ...)."""

    retryable = False


class StructuredOutputFailed(LLMError):
    """Structured output stayed invalid after the repair retries."""

    retryable = False


class BudgetExceeded(LLMError):
    """Raised by the gateway itself, before any provider call."""

    retryable = False


class ProviderError(LLMError):
    """Anything from the provider that doesn't map to a more specific class."""

    retryable = True
