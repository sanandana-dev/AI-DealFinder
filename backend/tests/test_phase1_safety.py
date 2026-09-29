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

    # When admin_api_key is unset, access is allowed without key
    monkeypatch.setattr(settings, "admin_api_key", "")
    res = client.post("/api/v1/admin/purge-mock-data")
    assert res.status_code == 200

    res_sched = client.post("/api/v1/scheduler/trigger-scan")
    assert res_sched.status_code in (200, 429)

    # When admin_api_key is set, unauthorized requests must be rejected with 403
    monkeypatch.setattr(settings, "admin_api_key", "secret-admin-pass-123")

    # Missing header
    res = client.post("/api/v1/admin/purge-mock-data")
    assert res.status_code == 403

    res_sched = client.post("/api/v1/scheduler/trigger-scan")
    assert res_sched.status_code == 403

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

    # Backward compatibility: GET /api/v1/admin/purge-mock-data
    res_get = client.get(
        "/api/v1/admin/purge-mock-data",
        headers={"X-Admin-Key": "secret-admin-pass-123"}
    )
    assert res_get.status_code == 200
    data = res_get.json()
    assert data["status"] == "ok"
    assert "deprecated" in data.get("warning", "").lower()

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
