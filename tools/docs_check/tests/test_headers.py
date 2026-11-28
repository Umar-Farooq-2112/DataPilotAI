from pathlib import Path

from tools.docs_check import headers

FIXTURES = Path(__file__).parent / "fixtures" / "headers"


def test_good_fixture_passes() -> None:
    assert headers.check(FIXTURES / "good") == []


def test_missing_front_matter_fails() -> None:
    problems = headers.check(FIXTURES / "bad_missing_front_matter")
    assert len(problems) == 1
    assert "missing front matter" in problems[0]


def test_missing_field_fails() -> None:
    problems = headers.check(FIXTURES / "bad_missing_field")
    assert len(problems) == 1
    assert "last_reviewed" in problems[0]
