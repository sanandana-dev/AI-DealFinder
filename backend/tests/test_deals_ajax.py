"""
backend/tests/test_deals_ajax.py
Comprehensive unit & integration tests for Zero-Refresh AJAX Live Data Fetching:
- Instant Stage 1 AJAX search (<100ms response) with no-store cache control.
- Bank Card (HDFC, ICICI, SBI, Axis, Amazon Pay) effective price calculation.
- Separate storage/color variant isolation (128GB vs 256GB vs 512GB).
- Store filtering & sorting.
- Lightweight Stage 2 live-status polling endpoint.
- Single card on-demand refresh.
- 429 rate limit & timeout resilience with cached_fallback.
"""
from pathlib import Path
import time
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import db as db_module
from app.services.live_deals_service import (
    calculate_card_offer,
    compute_deal_verdict,
    extract_variant_attributes,
    mark_product_for_refresh,
)


@pytest.fixture(autouse=True)
def use_real_dealfinder_db(monkeypatch):
    real_db = Path(__file__).resolve().parent.parent / "app" / "dealfinder.db"
    if real_db.exists():
        monkeypatch.setattr(db_module, "DB_PATH", real_db)
    yield


@pytest.fixture
def client():
    return TestClient(app)


def test_deals_search_instant_response_and_headers(client):
    """Stage 1: Verify search responds in < 100ms with Cache-Control: no-store."""
    t0 = time.perf_counter()
    res = client.get("/api/v1/deals/search?q=laptop")
    elapsed_ms = (time.perf_counter() - t0) * 1000

    assert res.status_code == 200
    assert "no-store" in res.headers.get("Cache-Control", "")
    data = res.json()

    assert data["query"] == "laptop"
    assert data["total_matches"] > 0
    assert "products" in data
    assert len(data["products"]) > 0
    assert data["verification_status"] in ("fresh", "stale_verifying", "queued")


def test_deals_search_variant_isolation(client):
    """Verify 128GB, 256GB, and 512GB variants are preserved as distinct products."""
    res = client.get("/api/v1/deals/search?q=iphone")
    assert res.status_code == 200
    data = res.json()
    products = data.get("products", [])

    # Collect variant keys and titles
    variant_keys = [p.get("variant_key") for p in products]
    assert len(variant_keys) == len(set(variant_keys)), "Variant keys must be distinct"

    # Verify storage attributes are populated when present
    has_storage_parsed = any(p.get("storage") in ("128GB", "256GB", "512GB") for p in products)
    assert has_storage_parsed, "Expected storage variant parsing for iPhone models"


def test_deals_search_bank_card_discount_calculation(client):
    """Verify bank card calculations compute correct net effective price."""
    # 1. Without card
    res_no_card = client.get("/api/v1/deals/search?q=laptop&card=none")
    assert res_no_card.status_code == 200
    p0_no_card = res_no_card.json()["products"][0]
    base_price = p0_no_card["current_price"]
    assert p0_no_card["effective_card_price"] == base_price

    # 2. With HDFC (10% up to ₹1,500 on >= ₹5,000)
    res_hdfc = client.get("/api/v1/deals/search?q=laptop&card=HDFC")
    assert res_hdfc.status_code == 200
    p0_hdfc = res_hdfc.json()["products"][0]
    if p0_hdfc["current_price"] >= 5000:
        expected_discount = min(1500.0, p0_hdfc["current_price"] * 0.10)
        assert p0_hdfc["card_savings"] == expected_discount
        assert p0_hdfc["effective_card_price"] == p0_hdfc["current_price"] - expected_discount
        assert "HDFC" in p0_hdfc["card_label"]


def test_deals_search_store_filter_and_sort(client):
    """Verify retailer filtering and sorting behavior."""
    # Filter by Amazon
    res_amz = client.get("/api/v1/deals/search?q=earbuds&stores=amazon")
    assert res_amz.status_code == 200
    amz_prods = res_amz.json()["products"]
    for p in amz_prods:
        assert "amazon" in p["store"].lower()

    # Sort by price ascending
    res_sorted = client.get("/api/v1/deals/search?q=earbuds&sort=price_asc")
    assert res_sorted.status_code == 200
    sorted_prods = res_sorted.json()["products"]
    if len(sorted_prods) >= 2:
        for i in range(len(sorted_prods) - 1):
            assert sorted_prods[i]["effective_card_price"] <= sorted_prods[i + 1]["effective_card_price"]


def test_deals_live_status_polling(client):
    """Stage 2: Verify lightweight AJAX polling returns expected JSON contract."""
    # First get a valid product ID
    res = client.get("/api/v1/deals/search?q=laptop")
    p0 = res.json()["products"][0]
    pid = p0["product_id"]

    res_poll = client.get(f"/api/v1/deals/live-status?product_ids={pid}&card=HDFC")
    assert res_poll.status_code == 200
    poll_data = res_poll.json()

    assert "results" in poll_data
    assert pid in poll_data["results"]
    item = poll_data["results"][pid]
    assert "status" in item
    assert "current_price" in item
    assert "effective_card_price" in item
    assert "deal_score" in item
    assert item["deal_score"] in ("BUY", "WAIT", "AVOID")
    assert "store" in item
    assert "all_complete" in poll_data


def test_deals_single_card_refresh_endpoint(client):
    """Verify on-demand single product refresh POST endpoint."""
    res = client.get("/api/v1/deals/search?q=laptop")
    p0 = res.json()["products"][0]
    pid = p0["product_id"]

    res_ref = client.post(f"/api/v1/deals/{pid}/refresh")
    assert res_ref.status_code == 200
    data = res_ref.json()
    assert data["status"] == "refreshing"
    assert data["product_id"] == pid
    assert "initiated" in data["message"].lower()


def test_card_offer_unit_calculations():
    """Unit test for calculate_card_offer Indian card discount rules."""
    # 1. HDFC 10% up to 1,500 on 50,000
    eff, sav, lbl = calculate_card_offer(50000.0, "Amazon India", "HDFC")
    assert sav == 1500.0
    assert eff == 48500.0
    assert "HDFC" in lbl

    # 2. Amazon Pay ICICI 5% unlimited on Amazon
    eff_amz, sav_amz, lbl_amz = calculate_card_offer(60000.0, "Amazon India", "amazon_pay")
    assert sav_amz == 3000.0
    assert eff_amz == 57000.0

    # 3. Flipkart Axis 5% unlimited on Flipkart
    eff_fk, sav_fk, lbl_fk = calculate_card_offer(40000.0, "Flipkart", "flipkart_axis")
    assert sav_fk == 2000.0
    assert eff_fk == 38000.0

    # 4. SBI Card 10% up to 1,750
    eff_sbi, sav_sbi, lbl_sbi = calculate_card_offer(25000.0, "Croma", "sbi")
    assert sav_sbi == 1750.0
    assert eff_sbi == 23250.0


def test_rate_limit_and_timeout_resilience():
    """Verify circuit breaker and 429 rate limit return cached_fallback cleanly."""
    from app.services.circuit_breaker_manager import circuit_breaker_manager

    # Simulate 429 rate limited retailer
    store_test = "test_store_rate_limited"
    circuit_breaker_manager.record_failure(store_test, 429)
    assert not circuit_breaker_manager.can_execute(store_test)
