from fastapi.testclient import TestClient

from apps.api.app import create_app


def test_healthz_ok(base_env: None) -> None:
    client = TestClient(create_app())
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_system_info_matches_contract(base_env: None, monkeypatch: object) -> None:
    client = TestClient(create_app())
    resp = client.get("/v1/system/info")
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "datapilot"
    assert body["env"] == "test"
    assert "version" in body
    assert "git_sha" in body


def test_unknown_route_returns_not_found_envelope(base_env: None) -> None:
    client = TestClient(create_app())
    resp = client.get("/no-such-route")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "not_found"
    assert "request_id" in body["error"]


def test_request_id_echoed_when_provided(base_env: None) -> None:
    client = TestClient(create_app())
    resp = client.get("/healthz", headers={"X-Request-Id": "req_fixed"})
    assert resp.headers["X-Request-Id"] == "req_fixed"


def test_request_id_generated_when_absent(base_env: None) -> None:
    client = TestClient(create_app())
    resp = client.get("/healthz")
    assert resp.headers["X-Request-Id"].startswith("req_")
