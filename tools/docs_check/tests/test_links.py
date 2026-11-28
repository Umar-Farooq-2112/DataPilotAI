from pathlib import Path

from tools.docs_check import links

FIXTURES = Path(__file__).parent / "fixtures" / "links"
REPO_ROOT = Path(__file__).resolve().parents[3]


def test_good_fixture_passes() -> None:
    assert links.check(FIXTURES / "good", REPO_ROOT) == []


def test_broken_link_fails() -> None:
    problems = links.check(FIXTURES / "bad_broken_link", REPO_ROOT)
    assert len(problems) == 1
    assert "broken relative link" in problems[0]


def test_missing_code_path_fails() -> None:
    problems = links.check(FIXTURES / "bad_missing_code_path", REPO_ROOT)
    assert len(problems) == 1
    assert "code path does not exist" in problems[0]


def test_draft_doc_skips_code_path_check() -> None:
    assert links.check(FIXTURES / "draft_ignored", REPO_ROOT) == []


def test_approved_doc_skips_code_path_check() -> None:
    # A spec is "approved" before it is built; its code paths may not exist yet.
    # Only `status: implemented` docs are held to the existence check.
    assert links.check(FIXTURES / "approved_not_checked", REPO_ROOT) == []
