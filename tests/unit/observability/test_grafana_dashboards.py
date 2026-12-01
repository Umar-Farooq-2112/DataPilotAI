"""SPEC-014 R5/AC11: the provisioned dashboard JSON is well-formed and self-consistent -- the part
of "JSON validated in CI" that needs no running stack. The rest of AC11 (Prometheus actually
scraping the collector, Tempo/Loki receiving data, Grafana loading the datasources/dashboards/alert
rules over its live API) is `tests/smoke/test_observability_stack.py`, a nightly Docker-only job.
"""

import json
from pathlib import Path

DASHBOARDS_DIR = Path("deploy/grafana/dashboards")
ALERTS_PATH = Path("deploy/grafana/alerts.yaml")

EXPECTED_DASHBOARD_FILES = {
    "platform-overview.json",
    "models-and-cost.json",
    "db-gateway-and-policy.json",
    "mcp-and-api.json",
}


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_every_required_dashboard_file_exists() -> None:
    actual = {p.name for p in DASHBOARDS_DIR.glob("*.json")}
    assert EXPECTED_DASHBOARD_FILES <= actual


def test_every_dashboard_is_valid_json_with_panels() -> None:
    for name in EXPECTED_DASHBOARD_FILES:
        data = _load(DASHBOARDS_DIR / name)
        assert data["title"]
        assert data["uid"]
        panels = data["panels"]
        assert isinstance(panels, list)
        assert len(panels) > 0
        for panel in panels:
            assert panel["title"]
            assert panel["targets"], f"panel {panel['title']!r} in {name} has no targets"


def test_dashboard_uids_are_unique() -> None:
    uids = [_load(DASHBOARDS_DIR / name)["uid"] for name in EXPECTED_DASHBOARD_FILES]
    assert len(uids) == len(set(uids))


def test_every_panel_metric_is_one_r4_declares() -> None:
    from core.observability.metrics import ALL_METRIC_NAMES

    for name in EXPECTED_DASHBOARD_FILES:
        data = _load(DASHBOARDS_DIR / name)
        for panel in data["panels"]:
            for target in panel["targets"]:
                expr = target["expr"]
                used = [m for m in ALL_METRIC_NAMES if m in expr]
                assert used, f"{name}/{panel['title']!r}: {expr!r} references no known dp_* metric"
