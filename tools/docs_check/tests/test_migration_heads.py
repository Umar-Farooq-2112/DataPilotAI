from pathlib import Path

from tools.docs_check import migration_heads as mh

FIXTURES = Path(__file__).parent / "fixtures"


def test_real_repo_has_a_single_head() -> None:
    assert mh.check_single_head() == []


def test_two_heads_fails(tmp_path: Path) -> None:
    migrations_dir = (FIXTURES / "migrations_two_heads" / "migrations").resolve()
    ini_path = tmp_path / "alembic.ini"
    ini_path.write_text(f"[alembic]\nscript_location = {migrations_dir}\n", encoding="utf-8")

    problems = mh.check_single_head(ini_path)
    assert len(problems) == 1
    assert "found 2" in problems[0]
