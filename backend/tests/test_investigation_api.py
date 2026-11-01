"""
Integration tests for Investigation API endpoints:
- POST /api/v1/investigate (validation, 202 accepted, 200 cache hit, in-flight dedupe)
- GET /api/v1/investigate/{id} (polling)
- Rate limiting (429 Too Many Requests)
- Feature flag disabling (503 Service Unavailable)
- GET /api/v1/products/{variant_key}/history backwards compatibility
"""

import json
import uuid
from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient

from app import db
from app.config import settings
from app.main import app
from app.services.investigation import RATE_LIMIT_BUCKETS


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_inv_api.db")
    db.init_db()
    RATE_LIMIT_BUCKETS.clear()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def test_post_investigate_valid_url(client):
    url = "https://www.amazon.in/dp/B0CHX1W1XY"
    res = client.post("/api/v1/investigate", json={"url": url})
    assert res.status_code == 202
    data = res.json()
    assert "investigation_id" in data
    assert data["status"] == "running"
    assert data["canonical_url"] == "https://www.amazon.in/dp/B0CHX1W1XY"
    assert data["store_id"] == "amazon_in"

    # Second immediate call with identical canonical URL returns the SAME investigation_id (idempotent in-flight dedupe)
    res_dup = client.post("/api/v1/investigate", json={"url": url + "?ref=dup_test"})
    assert res_dup.status_code in (200, 202)
    assert res_dup.json()["investigation_id"] == data["investigation_id"]


def test_post_investigate_cache_hit(client):
    canonical_url = "https://www.amazon.in/dp/B0CHX1W1XY"
    inv_id = uuid.uuid4().hex

    # Insert a fresh completed investigation
    dummy_result = {
        "product": {"title": "Cached iPhone", "price": 69999.0},
        "verdict": {"decision": "BUY_NOW", "confidence": 85},
    }
    db.create_investigation(
        canonical_url=canonical_url,
        store_id="amazon_in",
        investigation_id=inv_id,
        stages_json="[]",
    )
    db.update_investigation(
        inv_id,
        status="completed",
        stage="analysis",
        result_json=json.dumps(dummy_result),
    )

    res = client.post("/api/v1/investigate", json={"url": canonical_url})
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "completed"
    assert data["result"]["product"]["title"] == "Cached iPhone"
    assert data["meta"]["served_from_cache"] is True


def test_post_investigate_validation_errors(client):
    # Invalid URL
    res_bad = client.post("/api/v1/investigate", json={"url": "not-a-url"})
    assert res_bad.status_code == 400
    assert res_bad.json()["error_code"] == "invalid_url"

    # Unsupported store
    res_unsup = client.post("/api/v1/investigate", json={"url": "https://www.ebay.com/itm/12345"})
    assert res_unsup.status_code == 400
    assert res_unsup.json()["error_code"] == "unsupported_store"

    # Recognized but unsupported store (Myntra/Ajio/Meesho)
    res_myntra = client.post("/api/v1/investigate", json={"url": "https://www.myntra.com/tshirt/123"})
    assert res_myntra.status_code == 400
    assert res_myntra.json()["error_code"] == "store_not_supported_yet"


def test_get_investigate_status_polling(client):
    inv_id = uuid.uuid4().hex
    canonical_url = "https://www.amazon.in/dp/B0CHX1W1XY"

    db.create_investigation(
        canonical_url=canonical_url,
        store_id="amazon_in",
        investigation_id=inv_id,
        stages_json=json.dumps([{"key": "detected", "status": "completed"}]),
    )

    res = client.get(f"/api/v1/investigate/{inv_id}")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "running"
    assert data["stage"] == "detected"
    assert len(data["stages"]) == 1

    # Unknown ID -> 404
    res_404 = client.get(f"/api/v1/investigate/{uuid.uuid4().hex}")
    assert res_404.status_code == 404


def test_investigate_rate_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "investigation_rate_limit_per_minute", 2)
    url = "https://www.amazon.in/dp/B0CHX1W1XY"

    # 1st request -> ok
    r1 = client.post("/api/v1/investigate", json={"url": url})
    assert r1.status_code in [200, 202]

    # 2nd request -> ok
    r2 = client.post("/api/v1/investigate", json={"url": url})
    assert r2.status_code in [200, 202]

    # 3rd request -> 429
    r3 = client.post("/api/v1/investigate", json={"url": "https://www.flipkart.com/p/item?pid=123"})
    assert r3.status_code == 429
    assert r3.json()["error_code"] == "rate_limited"


def test_investigate_feature_flag_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "investigation_enabled", False)

    res_post = client.post("/api/v1/investigate", json={"url": "https://www.amazon.in/dp/B0CHX1W1XY"})
    assert res_post.status_code == 503
    assert res_post.json()["error_code"] == "investigation_disabled"

    res_get = client.get("/api/v1/investigate/any_id")
    assert res_get.status_code == 503
    assert res_get.json()["error_code"] == "investigation_disabled"


def test_product_history_backwards_compatibility(client):
    variant_key = "history_compat_test"

    # Missing -> 404 preserved
    res_404 = client.get(f"/api/v1/products/{variant_key}/history")
    assert res_404.status_code == 404

    # Record price observation
    now = datetime.now(timezone.utc)
    db.record_price_observation(
        variant_key=variant_key,
        store_id="amazon_in",
        price=50000.0,
        mrp=60000.0,
        observed_at=now,
    )

    res = client.get(f"/api/v1/products/{variant_key}/history")
    assert res.status_code == 200
    data = res.json()

    # Original required keys
    assert data["variant_key"] == variant_key
    assert "stats" in data
    assert "prediction" in data
    assert "points" in data

    # Additive fields
    assert "daily" in data
    assert "windows" in data
    assert "observed_days" in data
    assert len(data["points"]) > 0
    # Every point must contain 'date' (YYYY-MM-DD) for chart labels
    assert "date" in data["points"][0]
    assert len(data["points"][0]["date"]) == 10
