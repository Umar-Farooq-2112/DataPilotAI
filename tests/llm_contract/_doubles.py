"""Shared helpers for the contract suite (R3/R18).

**Why these aren't VCR cassettes or respx mocks:** this environment's `openai`, `anthropic` and
`google-genai` SDK versions all build their HTTP clients on a package called `httpx2`, not the
standard `httpx` that `respx` (and `vcrpy`, which `pytest-recording` wraps) patches — confirmed by
inspecting `AsyncOpenAI()._client._transport`'s type at implementation time. Neither pre-approved
mocking dependency can intercept calls made through `httpx2`, so HTTP-layer cassettes would pass
vacuously (or silently hit the real network) rather than exercise the adapter's parsing code.

Instead, each test constructs the SDK's own real response/exception objects (e.g.
`openai.types.chat.ChatCompletion`, `anthropic.types.Message`, `google.genai.types.
GenerateContentResponse`, and the real `openai.AuthenticationError` / `anthropic.RateLimitError` /
`google.genai.errors.ClientError` classes) and monkeypatches only the provider's own client call
(`chat.completions.create`, `messages.create`, `generate_content`) to return or raise them. This
still proves the adapter maps the SDK's real types correctly — the part a cassette would actually
be checking — without needing network access or a cassette library that understands `httpx2`.
`jev.py` uses plain `httpx` directly (not an SDK with its own client), so its contract test below
uses `respx`, which works for it.
"""

from typing import Any
from unittest.mock import AsyncMock

import httpx2


def make_request(method: str = "POST", url: str = "https://example.invalid/") -> httpx2.Request:
    return httpx2.Request(method, url)


def make_http_response(
    status_code: int, *, json: Any = None, headers: dict[str, str] | None = None
) -> httpx2.Response:
    return httpx2.Response(status_code, json=json, headers=headers, request=make_request())


def patch_create(
    obj: Any, attr_path: str, result: Any = None, *, raises: Exception | None = None
) -> None:
    """Monkeypatches `obj.<attr_path>` (dot-separated) with an `AsyncMock` that returns `result`
    or raises `raises`."""
    parts = attr_path.split(".")
    target = obj
    for part in parts[:-1]:
        target = getattr(target, part)
    mock = AsyncMock(side_effect=raises) if raises is not None else AsyncMock(return_value=result)
    setattr(target, parts[-1], mock)
