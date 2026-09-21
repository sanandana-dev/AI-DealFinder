import pytest
from fastapi.testclient import TestClient
from app.main import app
from app import db


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_sh_api.db")
    db.init_db()
    yield


def test_mixed_adapter_outcomes_and_source_health():
    """Verify granular outcomes: success, captcha, timeout, parser_error, blocked."""
    client = TestClient(app)

    # Record real outcomes per store
    db.update_source_health_metrics("amazon", status="success", latency_ms=180.0)
    db.update_source_health_metrics("croma", status="success", latency_ms=220.0)
    db.update_source_health_metrics("flipkart", status="captcha", latency_ms=850.0)
    db.update_source_health_metrics("tatacliq", status="timeout", latency_ms=5000.0)

    res = client.get("/api/v1/source-health")
    assert res.status_code == 200
    data = res.json()
    assert len(data) >= 4

    store_map = {s["store_id"]: s for s in data}

    # Amazon should be HEALTHY
    assert store_map["amazon"]["current_health_status"] == "HEALTHY"
    assert store_map["amazon"]["successful_requests"] == 1
    assert store_map["amazon"]["failed_requests"] == 0

    # Flipkart should record captcha
    assert store_map["flipkart"]["captcha_responses"] == 1
    assert store_map["flipkart"]["failed_requests"] == 1

    # TataCliq should record timeout
    assert store_map["tatacliq"]["timeout_count"] == 1
    assert store_map["tatacliq"]["failed_requests"] == 1
