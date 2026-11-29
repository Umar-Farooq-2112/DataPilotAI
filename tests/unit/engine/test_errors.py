"""R6: engine error classes and the `error_payload` translation."""

import pytest

from core.engine.errors import (
    NodeNotImplemented,
    NonRetryableError,
    PolicyBlocked,
    RetryableError,
    StepSuspended,
    ValidationFailed,
    error_payload,
)


def test_retryable_error_default_code() -> None:
    exc = RetryableError("transient")
    assert exc.code == "retryable_error"


def test_retryable_error_custom_code() -> None:
    exc = RetryableError("transient", code="upstream_unavailable")
    assert exc.code == "upstream_unavailable"


def test_validation_failed_is_non_retryable() -> None:
    assert issubclass(ValidationFailed, NonRetryableError)
    assert ValidationFailed("bad").code == "validation_failed"


def test_policy_blocked_is_non_retryable() -> None:
    assert issubclass(PolicyBlocked, NonRetryableError)


def test_node_not_implemented_names_the_spec() -> None:
    exc = NodeNotImplemented("db_write", "SPEC-009")
    assert exc.code == "node_not_implemented"
    assert "db_write" in str(exc)
    assert "SPEC-009" in str(exc)


def test_step_suspended_carries_kind_ref_timeout() -> None:
    exc = StepSuspended("approval", "apr_123", timeout_seconds=600)
    assert exc.kind == "approval"
    assert exc.ref == "apr_123"
    assert exc.timeout_seconds == 600


def test_error_payload_shape() -> None:
    try:
        raise PolicyBlocked("nope", code="query_too_expensive")
    except PolicyBlocked as exc:
        payload = error_payload(exc)
    assert payload == {
        "code": "query_too_expensive",
        "message": "nope",
        "type": "PolicyBlocked",
    }


def test_error_payload_defaults_to_internal_error_for_a_bare_exception() -> None:
    payload = error_payload(ValueError("boom"))
    assert payload["code"] == "internal_error"
    assert payload["message"] == "boom"


@pytest.mark.parametrize("cls", [RetryableError, NonRetryableError])
def test_both_base_classes_accept_a_plain_message(cls: type) -> None:
    exc = cls("message only")
    assert str(exc) == "message only"
