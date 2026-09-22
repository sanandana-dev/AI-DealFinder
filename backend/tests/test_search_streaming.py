"""
Unit tests for Search Job Engine, SSE Streaming Delivery, and Batch DB Persistence.
"""
import json
import re
from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import db
from app.search.job_manager import search_job_manager


@pytest.fixture
def client():
    return TestClient(app)


def test_batch_persist_search_results(tmp_path):
    """Verify single-transaction batch persistence works cleanly."""
    obs = [
        ("test_var_key_1", "amazon_in", 49999.0, 59999.0, datetime.now(timezone.utc).isoformat(), "test_var_key_1", datetime.now(timezone.utc).isoformat(), "in_stock", "Retailer A"),
        ("test_var_key_1", "flipkart", 48999.0, 59999.0, datetime.now(timezone.utc).isoformat(), "test_var_key_1", datetime.now(timezone.utc).isoformat(), "in_stock", "Retailer B"),
    ]
    prods = [{
        "product_id": "test_prod_1",
        "variant_key": "test_var_key_1",
        "canonical_title": "Test Laptop 16GB",
        "brand": "TestBrand",
        "category": "laptops",
        "now_iso": datetime.now(timezone.utc).isoformat(),
        "score_ts": datetime.now(timezone.utc).isoformat(),
        "deal_score": 88.0,
    }]
    offers = [{
        "offer_id": "test_off_1",
        "product_id": "test_prod_1",
        "store_id": "amazon_in",
        "store_name": "Amazon",
        "url": "https://www.amazon.in/dp/B0TEST001",
        "current_price": 49999.0,
        "mrp": 59999.0,
        "availability": "in_stock",
        "now_iso": datetime.now(timezone.utc).isoformat(),
    }]

    # Should execute without errors
    db.batch_persist_search_results(obs, prods, offers)

    # Verify data exists
    history = db.get_history("test_var_key_1")
    assert len(history) >= 2


def test_search_local_catalog_deals():
    """Verify local catalog deals can be queried in milliseconds."""
    # Seed a deal
    db.upsert_deal(
        variant_key="test_deal_stream_var",
        product_title="Streaming Fast Laptop Dell XPS",
        brand="Dell",
        category="laptops",
        store_id="amazon_in",
        store_name="Amazon",
        url="https://amazon.in/dp/B0STREAMTEST",
        current_price=75000.0,
        mrp=95000.0,
        displayed_discount_pct=21.0,
        verified_discount_pct=21.0,
        deal_score=89.0,
        confidence=0.95,
        discount_tier="GREAT",
        availability="in_stock",
        is_suspicious_discount=False,
        source="amazon_in",
    )

    deals = db.search_local_catalog_deals("Dell XPS", limit=5)
    assert len(deals) > 0
    match = next((d for d in deals if d["variant_key"] == "test_deal_stream_var"), None)
    assert match is not None
    assert match["current_price"] == 75000.0


def test_search_stream_endpoint(client):
    """Verify GET /api/v1/search/stream emits SSE events with initial and completion events."""
    import time
    unique_q = f"stream_test_phone_{int(time.time() * 1000)}"
    res = client.get(f"/api/v1/search/stream?q={unique_q}")
    assert res.status_code == 200
    assert "text/event-stream" in res.headers["content-type"]

    body = res.text
    assert ("event: initial" in body) or ("event: cached_results" in body)
    assert "event: complete" in body

    # Extract job_id from initial event
    m = re.search(r'data:\s*({.*"job_id":\s*"([^"]+)".*})', body)
    assert m is not None, "Failed to parse job_id from SSE stream"
    data = json.loads(m.group(1))
    job_id = data["job_id"]
    assert job_id

    # Verify job status endpoint
    job_res = client.get(f"/api/v1/search/jobs/{job_id}")
    assert job_res.status_code == 200
    job_data = job_res.json()
    assert job_data["job_id"] == job_id
    assert job_data["status"] in ("completed", "streaming")
