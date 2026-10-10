"""
Automated regression tests for Category Deals & Scanner Resilience:
1. Category deals endpoint returns valid deals with 200 OK.
2. In-memory caching works and returns cached results within TTL.
3. Empty category returns total=0 and deals=[] without hanging or throwing 500.
4. Database error is handled gracefully without hanging (returns graceful fallback or stale cache).
5. Category details and taxonomy integrity.
"""
import pytest
from fastapi.testclient import TestClient
from app.main import app, _category_deals_cache


@pytest.fixture
def client():
    return TestClient(app)


def test_gaming_category_deals_success(client):
    from app import db
    db.upsert_deal(
        variant_key="test|gaming|deal|1",
        product_title="Gaming Laptop RTX 4060",
        brand="Asus",
        store_id="amazon_in",
        store_name="Amazon.in",
        url="https://amazon.in/dp/GAMING1",
        current_price=79990.0,
        mrp=99990.0,
        displayed_discount_pct=20.0,
        verified_discount_pct=20.0,
        deal_score=85.0,
        confidence=0.9,
        discount_tier="20-29",
        availability="in_stock",
        is_suspicious_discount=False,
        source="amazon_in",
        category="gaming",
    )
    res = client.get("/api/v1/categories/gaming/deals?page=1&per_page=60")
    assert res.status_code == 200
    data = res.json()
    assert data["category"] == "gaming"
    assert isinstance(data["deals"], list)
    assert len(data["deals"]) > 0
    assert data["total"] > 0
    # Verify deal structure
    deal = data["deals"][0]
    assert "product_title" in deal
    assert "current_price" in deal
    assert "store_name" in deal


def test_category_deals_cache(client):
    _category_deals_cache.clear()
    res1 = client.get("/api/v1/categories/gaming/deals?page=1&per_page=10")
    assert res1.status_code == 200
    cache_key = "gaming::1:10"
    assert cache_key in _category_deals_cache

    # Subsequent request hits in-memory cache
    res2 = client.get("/api/v1/categories/gaming/deals?page=1&per_page=10")
    assert res2.status_code == 200
    assert res2.json() == res1.json()


def test_nonexistent_category_deals_empty_response(client):
    res = client.get("/api/v1/categories/nonexistent_category_123/deals?page=1&per_page=20")
    assert res.status_code == 200
    data = res.json()
    assert data["category"] == "nonexistent_category_123"
    assert data["deals"] == []
    assert data["total"] == 0


def test_category_deals_db_error_graceful_handling(client, monkeypatch):
    from app import db

    def failing_get_deals(*args, **kwargs):
        raise RuntimeError("Simulated SQLite lock error")

    monkeypatch.setattr(db, "get_deals_paginated", failing_get_deals)
    _category_deals_cache.clear()

    res = client.get("/api/v1/categories/gaming/deals?page=1&per_page=20")
    assert res.status_code == 200
    data = res.json()
    assert data["category"] == "gaming"
    assert data["deals"] == []
    assert data["total"] == 0
    assert "error" in data


def test_scheduler_status_and_scan_state_fast(client):
    res_status = client.get("/api/v1/scheduler/status")
    assert res_status.status_code == 200
    res_state = client.get("/api/v1/scheduler/scan-state")
    assert res_state.status_code == 200
    assert "state" in res_state.json()
