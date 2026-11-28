import json
from pathlib import Path

from tools.docs_check import openapi_freshness as of
from tools.docs_check._openapi import generate_spec, write_spec


def test_matching_spec_passes(tmp_path: Path) -> None:
    spec = generate_spec()
    path = tmp_path / "openapi.yaml"
    write_spec(path, spec)
    assert of.check(path) == []


def test_missing_file_fails(tmp_path: Path) -> None:
    problems = of.check(tmp_path / "openapi.yaml")
    assert len(problems) == 1
    assert "does not exist" in problems[0]


def test_stale_spec_fails(tmp_path: Path) -> None:
    path = tmp_path / "openapi.yaml"
    path.write_text(json.dumps({"paths": {}}), encoding="utf-8")
    problems = of.check(path)
    assert len(problems) == 1
    assert "stale" in problems[0]
