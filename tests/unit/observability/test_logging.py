import io
import json
import logging

from core.observability.logging import JSONFormatter, log_context, register_secret_value


def _capture(logger_name: str, msg: str) -> dict[str, object]:
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JSONFormatter())
    logger.addHandler(handler)
    try:
        logger.info(msg)
    finally:
        logger.removeHandler(handler)
    return json.loads(stream.getvalue().strip())


def test_log_line_has_required_fields() -> None:
    payload = _capture("datapilot.test", "hello world")
    assert payload["msg"] == "hello world"
    assert payload["level"] == "INFO"
    assert payload["module"] == "datapilot.test"
    assert "ts" in payload


def test_context_vars_appear_when_bound() -> None:
    with log_context(tenant_id="ten_1", run_id="run_1", step_id="stp_1", request_id="req_1"):
        payload = _capture("datapilot.test.ctx", "with context")
    assert payload["tenant_id"] == "ten_1"
    assert payload["run_id"] == "run_1"
    assert payload["step_id"] == "stp_1"
    assert payload["request_id"] == "req_1"


def test_context_vars_absent_outside_context() -> None:
    payload = _capture("datapilot.test.noctx", "no context")
    assert "tenant_id" not in payload
    assert "request_id" not in payload


def test_context_resets_after_block() -> None:
    with log_context(request_id="req_inner"):
        pass
    payload = _capture("datapilot.test.after", "after block")
    assert "request_id" not in payload


def test_registered_secret_value_is_redacted_from_log_message() -> None:
    register_secret_value("super-secret-value-12345")
    payload = _capture("datapilot.test.secret", "connected with super-secret-value-12345")
    assert "super-secret-value-12345" not in json.dumps(payload)
    assert "***" in payload["msg"]  # type: ignore[operator]


def test_registered_secret_value_is_redacted_from_context_fields() -> None:
    register_secret_value("another-secret-99999")
    with log_context(request_id="req_another-secret-99999"):
        payload = _capture("datapilot.test.secret2", "no secret in the message itself")
    assert "another-secret-99999" not in json.dumps(payload)
