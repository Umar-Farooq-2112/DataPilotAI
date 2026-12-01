"""Structured JSON logging with request/run context carried via context variables (R5)."""

import json
import logging
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any

from opentelemetry import trace

# R8: values read from the secrets store are registered here and redacted from every log line,
# regardless of which field they show up in.
_redacted_values: set[str] = set()
_redacted_lock = threading.Lock()


def register_secret_value(value: str) -> None:
    if not value:
        return
    with _redacted_lock:
        _redacted_values.add(value)


def _redact(text: str) -> str:
    with _redacted_lock:
        values = list(_redacted_values)
    for value in values:
        text = text.replace(value, "***")
    return text


tenant_id_var: ContextVar[str | None] = ContextVar("tenant_id", default=None)
run_id_var: ContextVar[str | None] = ContextVar("run_id", default=None)
step_id_var: ContextVar[str | None] = ContextVar("step_id", default=None)
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
user_id_var: ContextVar[str | None] = ContextVar("user_id", default=None)  # SPEC-003 R4

_CONTEXT_VARS: dict[str, ContextVar[str | None]] = {
    "tenant_id": tenant_id_var,
    "run_id": run_id_var,
    "step_id": step_id_var,
    "request_id": request_id_var,
    "user_id": user_id_var,
}


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": _iso_timestamp(record.created, record.msecs),
            "level": record.levelname,
            "msg": record.getMessage(),
            "module": record.name,
        }
        for key, var in _CONTEXT_VARS.items():
            value = var.get()
            if value is not None:
                payload[key] = value
        # SPEC-014 R3: every log line emitted while a span is active carries that span's
        # trace_id/span_id, matching a trace's own ids exactly (hex, no "0x" prefix) so Grafana's
        # trace-to-logs/logs-to-trace links (R5) can join on them directly.
        span_context = trace.get_current_span().get_span_context()
        if span_context.is_valid:
            payload["trace_id"] = format(span_context.trace_id, "032x")
            payload["span_id"] = format(span_context.span_id, "016x")
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return _redact(json.dumps(payload, default=str))


def _iso_timestamp(created: float, msecs: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(created)) + f".{int(msecs):03d}Z"


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JSONFormatter())
    root.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


@contextmanager
def log_context(**kwargs: str | None) -> Iterator[None]:
    tokens: dict[str, Token[str | None]] = {}
    for key, value in kwargs.items():
        var = _CONTEXT_VARS.get(key)
        if var is None:
            continue
        tokens[key] = var.set(value)
    try:
        yield
    finally:
        for key, token in tokens.items():
            _CONTEXT_VARS[key].reset(token)
