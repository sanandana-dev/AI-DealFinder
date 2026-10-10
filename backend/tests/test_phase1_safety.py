import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.config import settings
from app import db


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_safety.db")
    db.init_db()
    yield


def test_admin_api_key_enforcement_and_scheduler(monkeypatch):
    client = TestClient(app)

    # S0.2: When admin_api_key is unset, admin endpoints fail closed with 503
    monkeypatch.setattr(settings, "admin_api_key", "")
    res = client.post("/api/v1/admin/purge-mock-data")
    assert res.status_code == 503

    res_sched = client.post("/api/v1/scheduler/trigger-scan")
    assert res_sched.status_code == 503

    # When admin_api_key is set, unauthorized requests must be rejected
    monkeypatch.setattr(settings, "admin_api_key", "secret-admin-pass-123")

    # Missing header -> 401 Unauthorized
    res = client.post("/api/v1/admin/purge-mock-data")
    assert res.status_code == 401

    res_sched = client.post("/api/v1/scheduler/trigger-scan")
    assert res_sched.status_code == 401

    # Wrong header -> 403 Forbidden
    res = client.post("/api/v1/admin/purge-mock-data", headers={"X-Admin-Key": "wrong"})
    assert res.status_code == 403

    # Correct header -> 200 OK
    res = client.post("/api/v1/admin/purge-mock-data", headers={"X-Admin-Key": "secret-admin-pass-123"})
    assert res.status_code == 200

    # Invalid header
    res = client.post(
        "/api/v1/admin/purge-mock-data",
        headers={"X-Admin-Key": "wrong-key"}
    )
    assert res.status_code == 403

    # Valid header on POST /api/v1/admin/purge-mock-data
    res_valid = client.post(
        "/api/v1/admin/purge-mock-data",
        headers={"X-Admin-Key": "secret-admin-pass-123"}
    )
    assert res_valid.status_code == 200
    assert res_valid.json()["status"] == "ok"

    # Phase 1: purge-mock-data changed to POST; GET is no longer supported
    res_get = client.get(
        "/api/v1/admin/purge-mock-data",
        headers={"X-Admin-Key": "secret-admin-pass-123"}
    )
    assert res_get.status_code in (404, 405)

    # Valid header on scheduler trigger-scan
    res_sched_valid = client.post(
        "/api/v1/scheduler/trigger-scan",
        headers={"X-Admin-Key": "secret-admin-pass-123"}
    )
    assert res_sched_valid.status_code in (200, 429)


def test_cors_origins_setting(monkeypatch):
    monkeypatch.setattr(settings, "cors_origins", "https://app.dealfinder.com,https://shop.dealfinder.com")
    assert settings.cors_origins_list == ["https://app.dealfinder.com", "https://shop.dealfinder.com"]

    monkeypatch.setattr(settings, "cors_origins", None)
    assert "http://localhost:3000" in settings.cors_origins_list
