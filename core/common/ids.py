"""Prefixed, time-sortable ids: `new_id("run") -> "run_<26-char ULID>"` (R2).

The ULID is generated in-house: a 48-bit millisecond timestamp plus 80 bits of randomness,
Crockford base32 encoded (26 characters, excludes I/L/O/U). Ids generated within the same
process stay monotonic even within the same millisecond, by incrementing the random part
instead of redrawing it.
"""

import os
import threading
import time
from typing import Literal, get_args

IdKind = Literal[
    "ten",
    "usr",
    "prj",
    "conn",
    "snap",
    "ki",
    "sug",
    "agt",
    "wf",
    "trg",
    "run",
    "stp",
    "att",
    "q",
    "se",
    "apr",
    "und",
    "llm",
    "mr",
    "mp",
    "cost",
    "nch",
    "ntf",
    "ep",
    "aud",
    "prep",
    "mcp",
    "bud",
    "whd",
]

VALID_PREFIXES: frozenset[str] = frozenset(get_args(IdKind))

_CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_CROCKFORD_SET = frozenset(_CROCKFORD_ALPHABET)
_ULID_LENGTH = 26
_RANDOM_BITS = 80
_MAX_RANDOM = (1 << _RANDOM_BITS) - 1

_lock = threading.Lock()
_last_ms = -1
_last_random = 0


class InvalidId(ValueError):
    """Raised when an id string has the wrong prefix, length or character set."""


def _next_timestamp_and_random() -> tuple[int, int]:
    global _last_ms, _last_random
    with _lock:
        now_ms = int(time.time() * 1000)
        if now_ms > _last_ms:
            _last_ms = now_ms
            _last_random = int.from_bytes(os.urandom(10), "big")
        else:
            _last_random += 1
            if _last_random > _MAX_RANDOM:
                _last_ms += 1
                _last_random = int.from_bytes(os.urandom(10), "big")
        return _last_ms, _last_random


def _encode_ulid(timestamp_ms: int, randomness: int) -> str:
    value = (timestamp_ms << _RANDOM_BITS) | randomness
    chars = [""] * _ULID_LENGTH
    for i in range(_ULID_LENGTH - 1, -1, -1):
        chars[i] = _CROCKFORD_ALPHABET[value & 0x1F]
        value >>= 5
    return "".join(chars)


def new_id(kind: IdKind) -> str:
    if kind not in VALID_PREFIXES:
        raise InvalidId(f"unknown id kind: {kind!r}")
    timestamp_ms, randomness = _next_timestamp_and_random()
    return f"{kind}_{_encode_ulid(timestamp_ms, randomness)}"


def parse_id(value: str, expected_kind: IdKind) -> str:
    prefix, sep, rest = value.partition("_")
    if not sep:
        raise InvalidId(f"not a valid id: {value!r}")
    if prefix != expected_kind:
        raise InvalidId(f"expected prefix {expected_kind!r}, got {prefix!r}")
    if len(rest) != _ULID_LENGTH:
        raise InvalidId(f"expected a {_ULID_LENGTH}-character ULID, got {len(rest)} characters")
    if not set(rest) <= _CROCKFORD_SET:
        raise InvalidId(f"{rest!r} is not valid Crockford base32 (uppercase, no I/L/O/U)")
    return value
