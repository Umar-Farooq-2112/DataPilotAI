"""WS4 Part C item 2's defense-in-depth fix: `PostgresConnector.preview_write`/`apply_write`'s
`rule_checker` parameter used to default to `None`, so a direct caller (anything other than
`core/engine/dbcontext.py`, which always binds a real checker) could silently skip confirmed-rule
checking just by omitting the keyword - fail OPEN, the opposite of CLAUDE.md's "fail closed".

The fix removes the default (kept required, typed `RuleChecker | None`, see
`core/connectors/base.py`'s `Connector` protocol and `core/connectors/postgres/connector.py`'s own
signatures): a caller that really means "no rule check" must now write `rule_checker=None` out
loud, so it can never happen by omission. This test asserts that fact directly from the live
signatures, and `tests/integration/test_postgres_connector.py`'s own connector-mechanics tests
(the only real callers that pass `rule_checker=None`) confirm the explicit opt-out still works.
"""

from __future__ import annotations

import inspect

from core.connectors.base import Connector
from core.connectors.postgres.connector import PostgresConnector


def _has_default(func: object, param_name: str) -> bool:
    sig = inspect.signature(func)  # type: ignore[arg-type]
    return sig.parameters[param_name].default is not inspect.Parameter.empty


def test_postgres_connector_preview_write_requires_rule_checker_explicitly() -> None:
    assert not _has_default(PostgresConnector.preview_write, "rule_checker")


def test_postgres_connector_apply_write_requires_rule_checker_explicitly() -> None:
    assert not _has_default(PostgresConnector.apply_write, "rule_checker")


def test_connector_protocol_requires_rule_checker_explicitly() -> None:
    assert not _has_default(Connector.preview_write, "rule_checker")
    assert not _has_default(Connector.apply_write, "rule_checker")


async def test_omitting_rule_checker_is_a_typeerror_not_a_silent_skip() -> None:
    """A caller that forgets `rule_checker` entirely now gets a `TypeError` at call time, never a
    write that quietly skipped confirmed-rule checking."""
    import pytest

    with pytest.raises(TypeError):
        await PostgresConnector.preview_write(  # type: ignore[call-arg]
            object(),  # type: ignore[arg-type]  # never reached - missing kwarg raises first
            sql=object(),  # type: ignore[arg-type]
            max_preview_rows=1,
            statement_timeout_ms=1,
        )
