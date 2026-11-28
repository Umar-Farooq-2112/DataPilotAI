from pathlib import Path

from tools.docs_check import endpoint_coverage as ec

FIXTURES = Path(__file__).parent / "fixtures" / "endpoints"
OPENAPI = FIXTURES / "openapi.yaml"


def test_good_fixture_passes() -> None:
    assert ec.check(OPENAPI, FIXTURES / "good") == []


def test_missing_section_fails() -> None:
    problems = ec.check(OPENAPI, FIXTURES / "missing_section")
    assert len(problems) == 1
    assert "no `## POST /v1/widgets` section" in problems[0]


def test_missing_heading_fails() -> None:
    problems = ec.check(OPENAPI, FIXTURES / "missing_heading")
    assert len(problems) == 1
    assert "### Errors" in problems[0]


def test_missing_openapi_file_fails(tmp_path: Path) -> None:
    problems = ec.check(tmp_path / "openapi.yaml", FIXTURES / "good")
    assert len(problems) == 1
    assert "does not exist" in problems[0]
