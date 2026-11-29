"""Argon2id password hashing and the minimum-length policy (SPEC-003 R1).

A hash is never logged: callers must not put `password_hash` in log fields or audit details
(`record_audit` already masks any key matching `password`).
"""

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

MIN_PASSWORD_LENGTH = 12

_hasher = PasswordHasher()

# A hash of a fixed, never-stored password, computed once at import time, used only to burn the
# same CPU time as a real verification when the looked-up user does not exist (R3: timing must
# not reveal which emails are registered).
_DUMMY_PASSWORD_HASH = _hasher.hash("datapilot-dummy-password-for-constant-time-login-checks")


class WeakPassword(ValueError):
    """Raised when a password is shorter than `MIN_PASSWORD_LENGTH`."""


def check_password_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPassword(f"password must be at least {MIN_PASSWORD_LENGTH} characters long")


def hash_password(password: str) -> str:
    """Validates the policy, then returns an argon2id hash."""
    check_password_policy(password)
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except Exception:
        # A malformed/foreign hash must never raise into the caller: treat as "does not match".
        return False


def verify_password_dummy(password: str = "") -> None:
    """Performs a real argon2 verification against a fixed hash so an unknown email takes about as
    long to reject as a wrong password for a real one (R3)."""
    try:
        _hasher.verify(_DUMMY_PASSWORD_HASH, password)
    except Exception:
        pass
