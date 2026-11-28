from pathlib import Path

from tools.docs_check import table_coverage as tc

FIXTURES = Path(__file__).parent / "fixtures" / "table_coverage"
TABLES = {"tenants", "users"}


def test_good_fixture_passes() -> None:
    assert tc.check(TABLES, FIXTURES / "good.md") == []


def test_missing_table_fails() -> None:
    problems = tc.check(TABLES, FIXTURES / "missing_table.md")
    assert len(problems) == 1
    assert "`users`" in problems[0]
    assert "not documented" in problems[0]


def test_extra_table_fails() -> None:
    problems = tc.check(TABLES, FIXTURES / "extra_table.md")
    assert len(problems) == 1
    assert "`nonexistent_table`" in problems[0]


def test_missing_doc_file_fails() -> None:
    problems = tc.check(TABLES, FIXTURES / "does-not-exist.md")
    assert len(problems) == 1
    assert "does not exist" in problems[0]


def test_real_data_model_doc_matches_real_metadata() -> None:
    from core.common.registry import Base

    problems = tc.check(set(Base.metadata.tables.keys()), Path("docs/architecture/data-model.md"))
    assert problems == []
