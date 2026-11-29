import pytest

from core.common.passwords import (
    MIN_PASSWORD_LENGTH,
    WeakPassword,
    hash_password,
    verify_password,
    verify_password_dummy,
)


def test_hash_and_verify_roundtrip() -> None:
    password_hash = hash_password("correct-horse-battery")
    assert verify_password(password_hash, "correct-horse-battery") is True


def test_verify_rejects_wrong_password() -> None:
    password_hash = hash_password("correct-horse-battery")
    assert verify_password(password_hash, "wrong-password") is False


def test_verify_rejects_malformed_hash() -> None:
    assert verify_password("not-a-real-hash", "anything") is False


def test_hash_never_equals_plaintext() -> None:
    password_hash = hash_password("correct-horse-battery")
    assert "correct-horse-battery" not in password_hash


def test_policy_rejects_short_password() -> None:
    with pytest.raises(WeakPassword):
        hash_password("short1")


def test_policy_accepts_minimum_length() -> None:
    password = "a" * MIN_PASSWORD_LENGTH
    password_hash = hash_password(password)
    assert verify_password(password_hash, password) is True


def test_verify_password_dummy_never_raises() -> None:
    verify_password_dummy("whatever")
    verify_password_dummy()
