"""
Tests for Step 4 Track Price API & Empirical Card Contracts
"""
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app import db


@pytest.fixture(autouse=True)
def init_test_db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_dealfinder.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()


def test_tracking_crud_lifecycle():
    client = TestClient(app)

    variant = "apple|iphone 15|128gb|none|black|none"

    # 1. Initial state: not tracked
    r = client.get(f"/api/v1/tracking/{variant}")
    assert r.status_code == 200
    assert r.json()["tracked"] is False
    assert r.json()["alert"] is None

    # 2. Register tracking rule
    payload = {
        "variant_key": variant,
        "product_title": "Apple iPhone 15 (128 GB) - Black",
        "target_price": 54999.0,
        "current_price": 62999.0,
        "store_id": "amazon_in"
    }
    r = client.post("/api/v1/tracking", json=payload)
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "success"
    assert data["alert"]["target_price"] == 54999.0

    # 3. Verify variant is tracked
    r = client.get(f"/api/v1/tracking/{variant}")
    assert r.status_code == 200
    assert r.json()["tracked"] is True
    assert r.json()["alert"]["variant_key"] == variant

    # 4. List all tracked alerts
    r = client.get("/api/v1/tracking")
    assert r.status_code == 200
    res = r.json()
    assert res["total"] >= 1
    assert any(a["variant_key"] == variant for a in res["alerts"])

    # 5. Delete alert
    r = client.delete(f"/api/v1/tracking/{variant}")
    assert r.status_code == 200
    assert r.json()["status"] == "deleted"

    # 6. Verify deleted
    r = client.get(f"/api/v1/tracking/{variant}")
    assert r.status_code == 200
    assert r.json()["tracked"] is False


def test_format_deal_row_empirical_contract():
    raw_row = {
        "id": 101,
        "variant_key": "samsung|galaxy s24|256gb|none|gray|none",
        "product_title": "Samsung Galaxy S24 5G (256GB)",
        "brand": "Samsung",
        "category": "mobiles",
        "store_id": "amazon_in",
        "store_name": "Amazon",
        "url": "https://www.amazon.in/dp/B0TEST",
        "affiliate_url": "https://www.amazon.in/dp/B0TEST?tag=test-21",
        "current_price": 69999.0,
        "mrp": 79999.0,
        "displayed_discount_pct": 12.5,
        "verified_discount_pct": 10.0,
        "deal_score": 84.0,
        "confidence": 0.88,
        "recommendation": "BUY",
        "confidence_level": "HIGH",
        "confidence_score": 0.88,
        "median_90d": 74999.0,
        "min_90d": 67999.0,
        "max_90d": 79999.0,
        "q1_price": 71999.0,
        "q3_price": 76999.0,
        "historical_position_score": 88.0,
        "cross_store_score": 80.0,
        "reference_price_score": 90.0,
        "score_updated_at": "2026-09-19T20:00:00Z",
        "availability": "in_stock",
        "is_suspicious_discount": False,
        "image_url": "https://m.media-amazon.com/images/test.jpg"
    }

    formatted = db.format_deal_row(raw_row)
    assert formatted["dealScore"] == 84.0
    assert formatted["recommendation"] == "BUY"
    assert formatted["confidence"] == "HIGH"
    assert formatted["confidenceScore"] == 0.88
    assert "subscores" in formatted
    assert formatted["subscores"]["historicalPosition"] == 88.0
    assert formatted["subscores"]["crossStoreCompetitiveness"] == 80.0
    assert formatted["subscores"]["referencePriceIntegrity"] == 90.0
    assert "evidence" in formatted
    assert formatted["evidence"]["rollingMedian90d"] == 74999.0
    assert formatted["evidence"]["historicalMin90d"] == 67999.0
    assert formatted["evidence"]["requiredDaysThreshold"] == 14
    assert "summaryRationale" in formatted


def test_format_deal_row_cold_product_contract():
    cold_row = {
        "id": 102,
        "variant_key": "aula|f2023 gaming keyboard|none|none|black|none",
        "product_title": "Aula F2023 Gaming Keyboard",
        "brand": "Aula",
        "current_price": 899.0,
        "mrp": 2999.0,
        "deal_score": None,
        "recommendation": "INSUFFICIENT_DATA",
        "observation_days": 4,
        "median_90d": None,
        "min_90d": None,
    }
    formatted = db.format_deal_row(cold_row)
    assert formatted["dealScore"] is None
    assert formatted["recommendation"] == "INSUFFICIENT_DATA"
    assert formatted["subscores"]["historicalPosition"] is None
    assert formatted["evidence"]["requiredDaysThreshold"] == 14
    assert formatted["evidence"]["rollingMedian90d"] is None
    assert formatted["evidence"]["observationDays"] == 4
    assert formatted["recommendation"] != "WAIT"
