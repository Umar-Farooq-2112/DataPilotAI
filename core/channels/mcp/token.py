"""MCP endpoint bearer tokens (SPEC-013 R5): 32 random bytes, base64url, prefixed `dp_mcp_`.
Stored only as a sha256 hex digest; compared in constant time so a timing side-channel can never
reveal how many leading bytes of a guess were correct."""

from __future__ import annotations

import hashlib
import hmac
import secrets

TOKEN_PREFIX = "dp_mcp_"
TOKEN_RANDOM_BYTES = 32


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_RANDOM_BYTES)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_matches(token: str, *, token_hash: str) -> bool:
    return hmac.compare_digest(hash_token(token), token_hash)


__all__ = ["TOKEN_PREFIX", "generate_token", "hash_token", "token_matches"]
