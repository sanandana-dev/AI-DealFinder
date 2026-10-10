from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_api_endpoints.db")
    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def test_categories_endpoint_returns_data(client):
    res = client.get("/api/v1/categories")
    assert res.status_code == 200
    data = res.json()
    assert "categories" in data
    assert len(data["categories"]) >= 20


def test_deals_endpoints_and_filters(client):
    # Insert two test deals into DB
    deal_id_1, _ = db.upsert_deal(
        variant_key="var_1",
        product_title="iPhone 15 Pro",
        brand="Apple",
        store_id="amazon_in",
        store_name="Amazon.in",
        url="https://www.amazon.in/dp/B00001",
        current_price=119900.0,
        mrp=134900.0,
        displayed_discount_pct=11.0,
        verified_discount_pct=11.0,
        deal_score=88.0,
        confidence=0.9,
        discount_tier=None,
        availability="in_stock",
        is_suspicious_discount=False,
        source="amazon_in",
        category="smartphones",
    )

    deal_id_2, _ = db.upsert_deal(
        variant_key="var_2",
        product_title="boAt Rockerz 450",
        brand="boAt",
        store_id="flipkart",
        store_name="Flipkart",
        url="https://www.flipkart.com/boat-450",
        current_price=1299.0,
        mrp=3990.0,
        displayed_discount_pct=67.0,
        verified_discount_pct=65.0,
        deal_score=92.0,
        confidence=0.95,
        discount_tier="65-69",
        availability="in_stock",
        is_suspicious_discount=False,
        source="flipkart",
        category="audio",
    )

    # 1. /api/v1/deals
    res = client.get("/api/v1/deals")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 2
    assert len(data["deals"]) == 2

    # 2. Filter by category
    cat_res = client.get("/api/v1/deals?category=audio")
    assert cat_res.status_code == 200
    cat_data = cat_res.json()
    assert cat_data["total"] == 1
    assert cat_data["deals"][0]["product_title"] == "boAt Rockerz 450"

    # 3. Filter by min_discount
    disc_res = client.get("/api/v1/deals?min_discount=50")
    assert disc_res.status_code == 200
    disc_data = disc_res.json()
    assert disc_data["total"] == 1
    assert disc_data["deals"][0]["brand"] == "boAt"

    # 4. /api/v1/deals/trending
    trend_res = client.get("/api/v1/deals/trending")
    assert trend_res.status_code == 200
    assert len(trend_res.json()["deals"]) == 2
    # First should be boAt because score 92 > 88
    assert trend_res.json()["deals"][0]["deal_score"] == 92.0

    # 5. /api/v1/deals/big-discounts
    big_res = client.get("/api/v1/deals/big-discounts?min_discount=50")
    assert big_res.status_code == 200
    assert len(big_res.json()["deals"]) == 1

    # 6. /api/v1/deals/{deal_id}
    detail_res = client.get(f"/api/v1/deals/{deal_id_1}")
    assert detail_res.status_code == 200
    assert detail_res.json()["product_title"] == "iPhone 15 Pro"

    # 7. /api/v1/categories/{slug}/deals
    slug_res = client.get("/api/v1/categories/smartphones/deals")
    assert slug_res.status_code == 200
    assert slug_res.json()["total"] == 1


def test_admin_dashboard_endpoint(client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "admin_api_key", "admin-secret")
    res = client.get("/api/v1/admin/dashboard", headers={"X-Admin-Key": "admin-secret"})
    assert res.status_code == 200
    data = res.json()
    assert "total_products" in data
    assert "total_offers" in data
    assert "deals_today" in data
    assert "active_stores" in data


def test_product_history_includes_prediction(client):
    variant_key = "test_product_variant"
    now = datetime.now(timezone.utc)
    for i in range(10):
        db.record_price_observation(
            variant_key=variant_key,
            store_id="amazon_in",
            price=1000.0 - i * 10,
            mrp=1500.0,
            observed_at=now,
        )

    res = client.get(f"/api/v1/products/{variant_key}/history")
    assert res.status_code == 200
    data = res.json()
    assert "prediction" in data
    assert "direction" in data["prediction"]
    assert "disclaimer" in data["prediction"]
