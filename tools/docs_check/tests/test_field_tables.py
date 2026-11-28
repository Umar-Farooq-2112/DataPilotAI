from pathlib import Path

from tools.docs_check import field_tables as ft

FIXTURES = Path(__file__).parent / "fixtures" / "endpoints"
OPENAPI = FIXTURES / "openapi.yaml"


def test_good_fixture_passes() -> None:
    assert ft.check(OPENAPI, FIXTURES / "good") == []


def test_missing_response_field_fails() -> None:
    problems = ft.check(OPENAPI, FIXTURES / "missing_field")
    assert len(problems) == 1
    assert "`name`" in problems[0]
