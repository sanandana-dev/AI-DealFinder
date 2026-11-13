"""
backend/tests/test_price_intelligence_api.py
Comprehensive integration tests for all 9 Price Intelligence & Dataset API endpoints.
"""
import io
import json
from datetime import datetime, timezone, timedelta
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import db
from app.services.price_intelligence import price_intelligence_engine


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def seed_test_product():
    """Seed a test product with full price history into the isolated database."""
    conn = db.get_conn()
    now = datetime.now(timezone.utc)
    product_id = "prod_test_macbook_m3"
    variant_key = "vk_apple_macbook_m3_16gb_512gb_silver"

    try:
        # 1. Marketplace
        conn.execute(
            """
            INSERT OR IGNORE INTO marketplaces (id, slug, name, base_url, country_code, default_currency, is_active)
            VALUES (1, 'amazon-in', 'Amazon India', 'https://amazon.in', 'IN', 'INR', 1)
            """
        )

        # 2. Product
        conn.execute(
            """
            INSERT OR REPLACE INTO products (
                product_id, variant_key, canonical_title, title, normalized_title,
                brand, category, category_path, is_synthetic, first_seen_at, last_seen_at, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
            """,
            (
                product_id,
                variant_key,
                "Apple MacBook Air M3 (16GB RAM, 512GB SSD, Silver)",
                "Apple MacBook Air M3 (16GB RAM, 512GB SSD, Silver)",
                "apple macbook air m3 16gb ram 512gb ssd silver",
                "Apple",
                "Laptops",
                "Computers > Laptops",
                now.isoformat(),
                now.isoformat(),
                now.isoformat(),
                now.isoformat(),
            ),
        )

        # 3. Product Price
        cur = conn.execute(
            """
            INSERT INTO product_prices (
                product_id, marketplace_id, external_id, product_url,
                current_selling_price, current_mrp, currency, in_stock, dataset_source, last_observed_at, created_at
            )
            VALUES (?, 1, 'B0TESTMACBOOK', 'https://amazon.in/dp/B0TESTMACBOOK', 114900.0, 134900.0, 'INR', 1, 'test', ?, ?)
            """,
            (product_id, now.isoformat(), now.isoformat()),
        )
        product_price_id = cur.lastrowid

        # 4. Price History (10 daily observations)
        for i in range(10, -1, -1):
            obs_dt = now - timedelta(days=i * 5)
            # Baseline ~124900, latest drops to 114900
            p = 124900.0 if i > 0 else 114900.0
            conn.execute(
                """
                INSERT INTO price_history (
                    variant_key, store_id, price, selling_price, mrp,
                    observed_at, product_id, product_price_id, marketplace_id, in_stock
                )
                VALUES (?, 'amazon-in', ?, ?, 134900.0, ?, ?, ?, 1, 1)
                """,
                (variant_key, p, p, obs_dt.isoformat(), product_id, product_price_id),
            )

        # 5. Persist detection result
        price_intelligence_engine.evaluate_and_persist(
            product_id=product_id,
            product_price_id=product_price_id,
            conn=conn,
        )
        conn.commit()

        return product_id
    finally:
        conn.close()


def test_price_history_endpoint(client, seed_test_product):
    product_id = seed_test_product

    # Test /api prefix
    res = client.get(f"/api/products/{product_id}/price-history?days=90")
    assert res.status_code == 200
    data = res.json()
    assert data["product_id"] == product_id
    assert data["currency"] == "INR"
    assert len(data["series"]) >= 1
    amazon_series = data["series"][0]
    assert amazon_series["marketplace_slug"] == "amazon-in"
    assert len(amazon_series["observations"]) == 11

    # Test /api/v1 prefix
    res_v1 = client.get(f"/api/v1/products/{product_id}/price-history?days=90")
    assert res_v1.status_code == 200

    # Test 404 for unknown product
    res_404 = client.get("/api/products/unknown_product_9999/price-history")
    assert res_404.status_code == 404


def test_price_analysis_endpoint(client, seed_test_product):
    product_id = seed_test_product

    res = client.get(f"/api/products/{product_id}/price-analysis")
    assert res.status_code == 200
    data = res.json()
    assert data["product_id"] == product_id
    assert "deal_score" in data
    assert 0 <= data["deal_score"] <= 100
    assert data["deal_classification"] in (
        "Genuine Deal", "Good Deal", "Fair / Regular Price",
        "Overpriced / Poor Value", "Potentially Misleading Discount"
    )
    assert data["confidence"]["level"] in ("HIGH", "MEDIUM", "LOW")
    assert data["metrics"]["current_selling_price"] == 114900.0
    assert data["metrics"]["median_price"] == 124900.0
    assert "score_breakdown" in data
    assert "baseline_savings_points" in data["score_breakdown"]


def test_discount_authenticity_endpoint(client, seed_test_product):
    product_id = seed_test_product

    res = client.get(f"/api/products/{product_id}/discount-authenticity")
    assert res.status_code == 200
    data = res.json()
    assert data["product_id"] == product_id
    assert "deal_score" in data
    assert "deal_classification" in data
    assert "is_authentic" in data
    assert isinstance(data["is_authentic"], bool)
    assert "summary" in data


def test_deal_score_endpoint(client, seed_test_product):
    product_id = seed_test_product

    res = client.get(f"/api/products/{product_id}/deal-score")
    assert res.status_code == 200
    data = res.json()
    assert data["product_id"] == product_id
    assert "deal_score" in data
    assert "score_breakdown" in data
    assert "confidence" in data


def test_datasets_statistics_endpoint(client, seed_test_product):
    res = client.get("/api/datasets/statistics")
    assert res.status_code == 200
    data = res.json()
    assert data["total_products"] >= 1
    assert data["total_price_observations"] >= 11
    assert "marketplaces" in data
    assert "dataset_imports" in data

    # Test /api/v1 prefix
    res_v1 = client.get("/api/v1/datasets/statistics")
    assert res_v1.status_code == 200


def test_deals_genuine_and_suspicious_endpoints(client, seed_test_product):
    # Genuine deals
    res_gen = client.get("/api/deals/genuine?page=1&limit=10")
    assert res_gen.status_code == 200
    data_gen = res_gen.json()
    assert "deals" in data_gen
    assert "count" in data_gen

    # Suspicious deals
    res_susp = client.get("/api/deals/suspicious?page=1&limit=10")
    assert res_susp.status_code == 200
    data_susp = res_susp.json()
    assert "deals" in data_susp
    assert "count" in data_susp


def test_datasets_import_and_status_endpoints(client):
    csv_content = (
        "asin,title,price,listPrice,categoryName\n"
        "B0API001,FastAPI Test Keyboard,1499,2999,Keyboards\n"
        "B0API002,FastAPI Test Mouse,799,1499,Mice\n"
    )

    files = {"file": ("api_test.csv", io.BytesIO(csv_content.encode("utf-8")), "text/csv")}
    data = {"dataset_source": "amazon_api_test"}

    res = client.post("/api/datasets/import", files=files, data=data)
    assert res.status_code == 202
    resp_json = res.json()
    assert resp_json["status"] == "PROCESSING"
    import_id = resp_json["import_id"]

    # Poll status
    status_res = client.get(f"/api/datasets/import-status?import_id={import_id}")
    assert status_res.status_code == 200
    status_json = status_res.json()
    assert status_json["id"] == import_id
    assert status_json["dataset_source"] == "amazon_api_test"

    # Test 404 for unknown import ID
    unknown_res = client.get("/api/datasets/import-status?import_id=non-existent-uuid")
    assert unknown_res.status_code == 404
