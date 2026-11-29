"""R10/AC11: `GET /v1/nodes`, `POST /v1/workflows/validate`."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from apps.api.app import create_app
from apps.api.deps import AuthenticatedUser, require_admin

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "workflows"


def _authenticated_client() -> TestClient:
    app = create_app()
    app.dependency_overrides[require_admin] = lambda: AuthenticatedUser(
        id="usr_1", email="a@example.com", role="admin", tenant_id="ten_1", csrf="x"
    )
    return TestClient(app)


def test_get_nodes_returns_eleven_entries_with_valid_schemas(base_env: None) -> None:
    client = _authenticated_client()
    resp = client.get("/v1/nodes")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 11
    assert sum(1 for n in body if n["kind"] == "trigger") == 2
    assert sum(1 for n in body if n["kind"] == "block") == 9
    for entry in body:
        schema = entry["config_schema"]
        assert schema.get("type") == "object" or "oneOf" in schema or "discriminator" in schema
        for field in (
            "type",
            "kind",
            "version",
            "category",
            "display_name",
            "description",
            "side_effects",
            "output_schema",
            "example",
        ):
            assert field in entry


def test_validate_valid_workflow_returns_valid_true(base_env: None) -> None:
    client = _authenticated_client()
    definition = json.loads((FIXTURES / "valid" / "minimal.json").read_text(encoding="utf-8"))
    resp = client.post("/v1/workflows/validate", json={"definition": definition})
    assert resp.status_code == 200
    body = resp.json()
    assert body["valid"] is True
    assert body["errors"] == []


def test_validate_invalid_workflow_returns_valid_false_with_200(base_env: None) -> None:
    client = _authenticated_client()
    definition = json.loads(
        (FIXTURES / "invalid" / "unknown_node_type.json").read_text(encoding="utf-8")
    )
    resp = client.post("/v1/workflows/validate", json={"definition": definition})
    assert resp.status_code == 200
    body = resp.json()
    assert body["valid"] is False
    assert any(issue["code"] == "unknown_node_type" for issue in body["errors"])


def test_validate_malformed_request_body_is_400(base_env: None) -> None:
    client = _authenticated_client()
    resp = client.post("/v1/workflows/validate", json={"not_definition": {}})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "validation_failed"
