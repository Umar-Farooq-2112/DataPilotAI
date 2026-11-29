"""R12/AC1/AC2/AC3/AC12: every fixture in tests/fixtures/workflows/{valid,invalid}/ validates (or
fails) exactly as expected."""

import json
from pathlib import Path

import pytest

from core.workflows.validate import validate

FIXTURES = Path(__file__).parents[2] / "fixtures" / "workflows"
VALID_DIR = FIXTURES / "valid"
INVALID_DIR = FIXTURES / "invalid"


def _valid_files() -> list[Path]:
    return sorted(VALID_DIR.glob("*.json"))


def _invalid_files() -> list[Path]:
    return sorted(p for p in INVALID_DIR.glob("*.json") if not p.name.endswith(".expected.json"))


def _load_json(path: Path) -> dict:
    # A plain (non-async) helper so the blocking file read happens outside any `async def` body.
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", _valid_files(), ids=lambda p: p.stem)
async def test_valid_fixture_has_no_errors(path: Path) -> None:
    definition = _load_json(path)
    report = await validate(definition)
    assert report.valid is True, f"{path.name}: unexpected errors {report.errors}"
    assert report.errors == []


async def test_at_least_eight_valid_fixtures() -> None:
    assert len(_valid_files()) >= 8


async def test_at_least_thirty_invalid_fixtures() -> None:
    assert len(_invalid_files()) >= 30


@pytest.mark.parametrize("path", _invalid_files(), ids=lambda p: p.stem)
async def test_invalid_fixture_reports_expected_issues(path: Path) -> None:
    definition = _load_json(path)
    expected = _load_json(path.with_suffix("").with_suffix(".expected.json"))
    report = await validate(definition)
    assert report.valid is False, f"{path.name}: expected to be invalid"
    actual = {(issue.code, issue.path) for issue in report.errors}
    for item in expected["issues"]:
        assert (item["code"], item["path"]) in actual, (
            f"{path.name}: expected {item} in {sorted(actual)}"
        )


async def test_collects_all_issues_for_a_multi_problem_fixture() -> None:
    definition = _load_json(INVALID_DIR / "unreachable_node.json")
    report = await validate(definition)
    codes = [issue.code for issue in report.errors]
    assert codes.count("unreachable_node") == 2
    assert "cycle" in codes


def _load_schema_doc_example() -> dict:
    doc_path = Path(__file__).parents[3] / "docs" / "workflow" / "schema.md"
    text = doc_path.read_text(encoding="utf-8")
    # The example is the first fenced JSON block in the doc.
    first_fence = text.index("```json\n")
    end = text.index("\n```", first_fence)
    example_json = text[first_fence + len("```json\n") : end]
    return json.loads(example_json)


async def test_schema_example_doc_matches_fixture() -> None:
    definition = _load_schema_doc_example()
    report = await validate(definition)
    assert report.valid is True, report.errors
