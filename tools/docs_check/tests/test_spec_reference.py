from pathlib import Path

from tools.docs_check import spec_reference as sr

SPECS_DIR = Path("docs/specs")


def test_body_with_approved_spec_passes() -> None:
    assert sr.check("Implements SPEC-001 foundation work.", SPECS_DIR) == []


def test_body_without_spec_id_fails() -> None:
    problems = sr.check("No spec mentioned here.", SPECS_DIR)
    assert len(problems) == 1
    assert "must mention a spec id" in problems[0]


def test_body_with_unknown_spec_id_fails() -> None:
    problems = sr.check("See SPEC-999 for details.", SPECS_DIR)
    assert len(problems) == 1
    assert "999" in problems[0]
