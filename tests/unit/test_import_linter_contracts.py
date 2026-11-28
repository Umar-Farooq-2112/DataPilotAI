"""Proves the import-linter contracts (R14) actually fail on a violation, not just pass
vacuously, and that the real repo's contracts currently hold."""

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VIOLATION_FIXTURE = Path(__file__).parent / "fixtures" / "import_linter" / "violation"


def test_contract_fails_on_a_real_violation() -> None:
    result = subprocess.run(
        ["lint-imports", ".importlinter"],
        cwd=VIOLATION_FIXTURE,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "BROKEN" in result.stdout
    assert "badpkg.core is not allowed to import openai" in result.stdout


def test_real_repo_contracts_pass() -> None:
    result = subprocess.run(
        ["lint-imports"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 broken" in result.stdout
