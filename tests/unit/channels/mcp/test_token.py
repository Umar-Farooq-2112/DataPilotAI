"""MCP endpoint tokens (SPEC-013 R5)."""

from __future__ import annotations

from core.channels.mcp.token import TOKEN_PREFIX, generate_token, hash_token, token_matches


def test_generated_token_has_the_dp_mcp_prefix_and_is_unique() -> None:
    a, b = generate_token(), generate_token()
    assert a.startswith(TOKEN_PREFIX)
    assert b.startswith(TOKEN_PREFIX)
    assert a != b


def test_token_matches_only_the_right_hash() -> None:
    token = generate_token()
    stored = hash_token(token)
    assert token_matches(token, token_hash=stored) is True
    assert token_matches(generate_token(), token_hash=stored) is False


def test_hash_never_equals_the_raw_token() -> None:
    token = generate_token()
    assert hash_token(token) != token
