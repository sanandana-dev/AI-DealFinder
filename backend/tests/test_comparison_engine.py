"""
Unit & Integration Tests for DealFinder Comparison Engine:
- Spec extraction & confidence
- Dynamic weight renormalization (Zero Hallucination)
- Price intelligence & fake discount detection
- Marginal value & persona evaluations
- Key differences synthesis
- API endpoints: GET /api/v1/compare and /api/v1/compare/suggest
"""

import json
import uuid
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.services.comparison import compare_products
from app.services.comparison.differences import generate_key_differences
from app.services.comparison.marginal_value import analyze_marginal_value
from app.services.comparison.personas import evaluate_all_personas
from app.services.comparison.price_intel import compute_relative_price_scores, evaluate_product_pricing
from app.services.comparison.review_intel import evaluate_product_reviews
from app.services.comparison.scoring import calculate_composite_scores
from app.services.comparison.seller_intel import evaluate_seller_and_policy
from app.services.comparison.spec_compare import compare_product_specs
from app.services.spec_extractor import extract_specs_from_product


@pytest.fixture
def client():
    return TestClient(app)


def test_spec_extraction_from_title_and_columns():
    """Verify that spec extractor correctly extracts structured & regex specs with units."""
    sample = {
        "product_id": "test_phone_123",
        "title": "Samsung Galaxy S24 Ultra 5G (Titanium Gray, 12GB RAM, 256GB Storage, 5000mAh Battery, 45W Fast Charging, 120Hz Dynamic AMOLED, 200MP Camera, Snapdragon 8 Gen 3)",
        "brand": "Samsung",
        "category": "smartphones",
        "storage": "256",
        "ram": "12",
        "color": "Titanium Gray",
    }
    specs = extract_specs_from_product(sample)
    spec_map = {s["spec_key"]: s for s in specs}

    assert "ram" in spec_map
    assert spec_map["ram"]["spec_value"] == "12"
    assert spec_map["ram"]["confidence"] >= 0.9  # Column match

    assert "storage" in spec_map
    assert spec_map["storage"]["spec_value"] == "256"

    assert "battery_mah" in spec_map
    assert spec_map["battery_mah"]["spec_value"] == "5000"
    assert spec_map["battery_mah"]["unit"] == "mAh"

    assert "refresh_rate_hz" in spec_map
    assert spec_map["refresh_rate_hz"]["spec_value"] == "120"

    assert "fast_charging_w" in spec_map
    assert spec_map["fast_charging_w"]["spec_value"] == "45"

    assert "camera_mp" in spec_map
    assert spec_map["camera_mp"]["spec_value"] == "200"

    assert "5g_support" in spec_map
    assert "display_type" in spec_map
    assert "AMOLED" in spec_map["display_type"]["spec_value"]


def test_spec_compare_and_weight_renormalization():
    """Verify that specs compare row-by-row, winners are identified, and weights renormalize."""
    p1 = {
        "product_id": "phone_a",
        "specs": {
            "ram": {"spec_key": "ram", "spec_value": "16", "unit": "GB"},
            "storage": {"spec_key": "storage", "spec_value": "512", "unit": "GB"},
            "battery_mah": {"spec_key": "battery_mah", "spec_value": "5000", "unit": "mAh"},
        },
    }
    p2 = {
        "product_id": "phone_b",
        "specs": {
            "ram": {"spec_key": "ram", "spec_value": "8", "unit": "GB"},
            "storage": {"spec_key": "storage", "spec_value": "256", "unit": "GB"},
            "battery_mah": {"spec_key": "battery_mah", "spec_value": "5000", "unit": "mAh"},
        },
    }

    res = compare_product_specs([p1, p2], category="smartphones")
    rows = {r["key"]: r for r in res["spec_rows"]}

    assert rows["ram"]["winner_index"] == 0  # 16 GB beats 8 GB
    assert rows["storage"]["winner_index"] == 0  # 512 GB beats 256 GB
    assert rows["battery_mah"]["winner_index"] is None  # Tie at 5000 mAh

    # Phone A must have higher spec score
    assert res["spec_scores"][0] > res["spec_scores"][1]


def test_price_intelligence_evaluation():
    """Verify price intelligence evaluates verified discount, fake discount anomaly, and honesty."""
    p_honest = {
        "product_id": "item_honest",
        "best_offer": {
            "current_price": 50000.0,
            "mrp": 60000.0,
            "store_id": "amazon_in",
        },
        "price_history_series": [
            {"day": "2026-10-01", "min_price": 60000.0, "max_mrp": 60000.0},
            {"day": "2026-10-05", "min_price": 58000.0, "max_mrp": 60000.0},
            {"day": "2026-10-10", "min_price": 55000.0, "max_mrp": 60000.0},
            {"day": "2026-10-15", "min_price": 50000.0, "max_mrp": 60000.0},
        ],
    }
    p_fake = {
        "product_id": "item_fake",
        "best_offer": {
            "current_price": 40000.0,
            "mrp": 90000.0,  # Inflated MRP
            "store_id": "flipkart",
        },
        "price_history_series": [
            {"day": "2026-10-01", "min_price": 40000.0, "max_mrp": 50000.0},
            {"day": "2026-10-05", "min_price": 40000.0, "max_mrp": 50000.0},
            {"day": "2026-10-10", "min_price": 40000.0, "max_mrp": 50000.0},
        ],
    }

    eval_honest = evaluate_product_pricing(p_honest)
    eval_fake = evaluate_product_pricing(p_fake)

    assert eval_honest["fake_discount_detected"] is False
    assert eval_fake["fake_discount_detected"] is True
    assert eval_honest["history_depth"]["observed_days"] == 4
    assert eval_honest["price_sub_score"] > eval_fake["price_sub_score"]


def test_review_and_seller_intel():
    """Verify review confidence tiers and seller ratings adhere to Zero Hallucination."""
    p_with_review = {
        "best_offer": {
            "product_rating": 4.5,
            "product_rating_count": 1200,
            "store_id": "amazon_in",
            "seller_name": "Appario",
            "availability": "in_stock",
        },
        "all_offers": [],
        "policy": {"return_days": 7, "warranty_months": 12},
    }
    p_no_review = {
        "best_offer": {
            "product_rating": None,
            "product_rating_count": None,
            "store_id": "croma",
            "availability": "in_stock",
        },
        "all_offers": [],
    }

    rev_1 = evaluate_product_reviews(p_with_review)
    rev_2 = evaluate_product_reviews(p_no_review)

    assert rev_1["has_rating"] is True
    assert rev_1["confidence_tier"] == "high"
    assert rev_1["review_sub_score"] > 80.0

    assert rev_2["has_rating"] is False
    assert rev_2["review_sub_score"] is None
    assert "not currently indexed" in rev_2["disclosure"].lower() or "no verified" in rev_2["disclosure"].lower()

    sel_1 = evaluate_seller_and_policy(p_with_review)
    assert sel_1["return_days"] == 7
    assert sel_1["seller_sub_score"] >= 90.0


def test_marginal_value_analysis():
    """Verify marginal value logic classifies upgrade appropriately."""
    products = [{"title": "Base Phone"}, {"title": "Pro Phone"}]
    price_evals = [{"current_price": 40000.0}, {"current_price": 50000.0}]
    spec_rows = [
        {"display_name": "RAM", "winner_index": 1, "values": ["8 GB", "16 GB"]},
        {"display_name": "Storage", "winner_index": 1, "values": ["128 GB", "256 GB"]},
        {"display_name": "Refresh Rate", "winner_index": 1, "values": ["60 Hz", "120 Hz"]},
    ]

    res = analyze_marginal_value(products, price_evals, spec_rows)
    assert res["has_marginal_analysis"] is True
    assert res["price_delta_inr"] == 10000
    assert res["verdict"] == "JUSTIFIED_UPGRADE"
    assert len(res["upgrades"]) == 3


def test_persona_evaluations():
    """Verify that all 4 personas generate recommendations."""
    products = [{"product_id": "p1", "title": "Budget Beast"}, {"product_id": "p2", "title": "Flagship Pro"}]
    price_scores = [95.0, 60.0]
    spec_scores = [60.0, 95.0]
    review_evals = [{"has_rating": False}, {"has_rating": False}]
    seller_evals = [{"seller_sub_score": 80.0}, {"seller_sub_score": 85.0}]

    personas = evaluate_all_personas(
        products=products,
        price_scores=price_scores,
        spec_scores=spec_scores,
        review_evals=review_evals,
        seller_evals=seller_evals,
        category="smartphones",
    )
    p_map = {p["id"]: p for p in personas}

    assert "value_hunter" in p_map
    assert "quality_first" in p_map
    assert "feature_seeker" in p_map
    assert "balanced" in p_map

    # Value hunter should pick p1 (higher price/deal score)
    assert p_map["value_hunter"]["recommended_index"] == 0
    # Feature seeker should pick p2 (higher spec score)
    assert p_map["feature_seeker"]["recommended_index"] == 1


def test_comparison_api_endpoints(client):
    """Integration test: API endpoints for comparison and suggestions."""
    # Seed 2 test products in DB
    pid_a = f"test_comp_a_{uuid.uuid4().hex[:8]}"
    pid_b = f"test_comp_b_{uuid.uuid4().hex[:8]}"
    vk_a = f"variant_{pid_a}"
    vk_b = f"variant_{pid_b}"

    now_iso = "2026-11-08T12:00:00"
    with db._lock:
        conn = db.get_conn()
        try:
            conn.execute(
                """
                INSERT INTO products (product_id, variant_key, title, canonical_title, brand, category, deal_score, first_seen_at, last_seen_at)
                VALUES (?, ?, 'Test Phone Alpha (128GB)', 'Test Phone Alpha (128GB)', 'AlphaBrand', 'smartphones', 85.0, ?, ?)
                """,
                (pid_a, vk_a, now_iso, now_iso),
            )
            conn.execute(
                """
                INSERT INTO products (product_id, variant_key, title, canonical_title, brand, category, deal_score, first_seen_at, last_seen_at)
                VALUES (?, ?, 'Test Phone Beta (256GB)', 'Test Phone Beta (256GB)', 'BetaBrand', 'smartphones', 80.0, ?, ?)
                """,
                (pid_b, vk_b, now_iso, now_iso),
            )
            conn.execute(
                """
                INSERT INTO offers (offer_id, product_id, store_id, store_name, url, current_price, mrp, availability, last_seen_at)
                VALUES (?, ?, 'amazon_in', 'Amazon India', 'https://amazon.in/dp/test1', 25000.0, 30000.0, 'in_stock', ?)
                """,
                (f"off_{pid_a}", pid_a, now_iso),
            )
            conn.execute(
                """
                INSERT INTO offers (offer_id, product_id, store_id, store_name, url, current_price, mrp, availability, last_seen_at)
                VALUES (?, ?, 'flipkart', 'Flipkart', 'https://flipkart.com/p/test2', 30000.0, 35000.0, 'in_stock', ?)
                """,
                (f"off_{pid_b}", pid_b, now_iso),
            )
            conn.commit()
        finally:
            conn.close()

    # 1. Valid comparison request (GET /api/v1/compare?keys=...)
    res = client.get(f"/api/v1/compare?keys={vk_a},{vk_b}")
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert len(data["products"]) == 2
    assert "verdict" in data
    assert "key_differences" in data
    assert "marginal_value" in data
    assert "personas" in data
    assert "spec_table" in data

    # 2. Insufficient keys (< 2) returns 400
    res_bad = client.get(f"/api/v1/compare?keys={vk_a}")
    assert res_bad.status_code == 400

    # 3. Nonexistent keys returns 404
    res_404 = client.get("/api/v1/compare?keys=nonexistent_1,nonexistent_2")
    assert res_404.status_code == 404

    # 4. Suggestions endpoint (GET /api/v1/compare/suggest?key=...)
    res_sugg = client.get(f"/api/v1/compare/suggest?key={vk_a}")
    assert res_sugg.status_code == 200
    sugg_data = res_sugg.json()
    assert "suggestions" in sugg_data
    assert any(s["product_id"] == pid_b for s in sugg_data["suggestions"])
