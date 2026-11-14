"""
tests/test_price_trap_detector_pro.py
Comprehensive test suite for Price Trap Detector — Professional Edition.
Tests all multi-dimensional trap algorithms, real-time validation pipelines,
deal stacking, seller profiling, cross-marketplace auditing, and user-centric fit scores.
"""
from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import db
from app.services.url_resolver import resolve_url
from app.services.price_trap_detector_pro import (
    calculate_percentile,
    compute_rolling_percentiles,
    HistoricalPriceAnomalyDetector,
    SellerBehaviorProfiler,
    DealStackingAnalyzer,
    VariantTrapDetector,
    MarketplaceCrossAuditor,
    RealtimeValidationPipeline,
    UserCentricIntelligence,
    DealEvidenceCardBuilder,
)
from app.services.price_intelligence import price_intelligence_engine


# ---------------------------------------------------------------------------
# 1. Percentile Math Tests
# ---------------------------------------------------------------------------

def test_percentile_calculations():
    # Linear interpolation: sorted [10, 20, 30, 40, 50]
    prices = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert calculate_percentile(prices, 50) == 30.0
    assert calculate_percentile(prices, 10) == 14.0
    assert calculate_percentile(prices, 90) == 46.0

    pcts = compute_rolling_percentiles([100.0, 200.0, 300.0, 400.0, 500.0])
    assert pcts["p50"] == 300.0
    assert pcts["p10"] == 140.0
    assert pcts["p90"] == 460.0


# ---------------------------------------------------------------------------
# 2. Historical Price Anomaly Tests
# ---------------------------------------------------------------------------

def test_overpriced_percentile_peak():
    now = datetime.now(timezone.utc)
    # 90-day prices ranging from 10k to 15k
    norm_obs = [
        {"selling_price": 10000.0, "dt": now - timedelta(days=80)},
        {"selling_price": 11000.0, "dt": now - timedelta(days=60)},
        {"selling_price": 11500.0, "dt": now - timedelta(days=40)},
        {"selling_price": 12000.0, "dt": now - timedelta(days=20)},
        {"selling_price": 15000.0, "dt": now - timedelta(days=5)},
    ]
    # At 15,500, price is at peak ceiling (> p90)
    flags, summary = HistoricalPriceAnomalyDetector.evaluate(15500.0, norm_obs, now)
    assert any(f["code"] == "OVERPRICED_PERCENTILE_PEAK" for f in flags)
    assert summary["is_in_top_decile"] is True


def test_genuine_deal_p10():
    now = datetime.now(timezone.utc)
    norm_obs = [
        {"selling_price": 25000.0, "dt": now - timedelta(days=70)},
        {"selling_price": 24000.0, "dt": now - timedelta(days=50)},
        {"selling_price": 23500.0, "dt": now - timedelta(days=30)},
        {"selling_price": 24500.0, "dt": now - timedelta(days=10)},
        {"selling_price": 18000.0, "dt": now - timedelta(days=1)},
    ]
    flags, summary = HistoricalPriceAnomalyDetector.evaluate(18000.0, norm_obs, now)
    assert any(f["code"] == "GENUINE_DEAL_P10" for f in flags)
    assert summary["is_in_bottom_decile"] is True


def test_flash_sale_recovery_trap():
    now = datetime.now(timezone.utc)
    # Price was 50k, dropped to 30k for 2 days, then recovered back to 49k
    norm_obs = [
        {"selling_price": 50000.0, "dt": now - timedelta(days=25)},
        {"selling_price": 30000.0, "dt": now - timedelta(days=20)},  # -40% flash crash
        {"selling_price": 49000.0, "dt": now - timedelta(days=15)},  # recovered
        {"selling_price": 49500.0, "dt": now - timedelta(days=1)},
    ]
    flags, _ = HistoricalPriceAnomalyDetector.evaluate(49500.0, norm_obs, now)
    assert any(f["code"] == "FLASH_SALE_RECOVERY_TRAP" for f in flags)


# ---------------------------------------------------------------------------
# 3. Seller Behavior Profiling Tests
# ---------------------------------------------------------------------------

def test_seller_weekly_price_cycling():
    now = datetime.now(timezone.utc)
    # Cyclical up-down swings every 7 days
    norm_obs = [
        {"selling_price": 2000.0, "dt": now - timedelta(days=42)},
        {"selling_price": 1500.0, "dt": now - timedelta(days=35)},
        {"selling_price": 2200.0, "dt": now - timedelta(days=28)},
        {"selling_price": 1450.0, "dt": now - timedelta(days=21)},
        {"selling_price": 2100.0, "dt": now - timedelta(days=14)},
        {"selling_price": 1500.0, "dt": now - timedelta(days=7)},
        {"selling_price": 2150.0, "dt": now},
    ]
    flags, profile = SellerBehaviorProfiler.profile(
        seller_name="DealKing Retail",
        seller_rating=4.2,
        seller_reviews_count=500,
        norm_obs=norm_obs,
        current_price=2150.0,
        p_baseline=1800.0,
    )
    assert any(f["code"] == "SELLER_WEEKLY_PRICE_CYCLING" for f in flags)
    assert "⭐⭐⭐⭐" in profile["trust_badge"]


def test_suspicious_new_seller_pricing():
    flags, profile = SellerBehaviorProfiler.profile(
        seller_name="BrandNewScamStore",
        seller_rating=2.5,
        seller_reviews_count=1,
        norm_obs=[],
        current_price=25000.0,
        p_baseline=60000.0,  # 58% below median with 1 review!
    )
    assert any(f["code"] == "SUSPICIOUS_NEW_SELLER_PRICING" for f in flags)
    assert profile["trust_level"] == "LOW"


# ---------------------------------------------------------------------------
# 4. Deal & Coupon Stacking Tests
# ---------------------------------------------------------------------------

def test_effective_price_stacking_calculation():
    # Listed: 40,000, MRP: 50,000, 10% HDFC Instant discount up to 2000, 1000 coupon, 2000 exchange
    flags, breakdown = DealStackingAnalyzer.calculate_effective_price(
        listed_price=40000.0,
        mrp=50000.0,
        p_baseline=42000.0,
        bank_offer_text="10% Instant Discount up to ₹2,000 on HDFC Cards",
        coupon_text="Apply coupon for ₹1,000 off",
        exchange_bonus=2000.0,
        no_cost_emi_months=6,
    )
    # Bank = 2000, Coupon = 1000, Exchange = 2000, EMI savings = ~2400 (40000 * 0.12 * 6/12 = 2400)
    assert breakdown["bank_offer"]["amount"] == 2000.0
    assert breakdown["coupon"]["amount"] == 1000.0
    assert breakdown["exchange_bonus"] == 2000.0
    assert breakdown["no_cost_emi_savings"]["amount"] == 2400.0
    # Net effective price = 40000 - (2000 + 1000 + 2000 + 2400) = 32,600
    assert breakdown["effective_price"] == 32600.0


def test_illusory_stacked_discount_trap():
    # Listed discount claims 50% off MRP (MRP: 10,000, Listed: 5,000)
    # But typical median baseline was 5,200!
    flags, breakdown = DealStackingAnalyzer.calculate_effective_price(
        listed_price=5000.0,
        mrp=10000.0,
        p_baseline=5200.0,
        bank_offer_text=None,
        coupon_text=None,
    )
    assert any(f["code"] == "ILLUSORY_STACKED_DISCOUNT" for f in flags)


# ---------------------------------------------------------------------------
# 5. Variant & Cross-Marketplace Auditing Tests
# ---------------------------------------------------------------------------

def test_variant_upsell_trap():
    siblings = [
        {"title": "Smartphone 16GB RAM 512GB Storage", "price": 36000.0}
    ]
    flags = VariantTrapDetector.audit_variants(
        current_title="Smartphone 8GB RAM 128GB Base Model",
        current_price=35000.0,
        sibling_variants=siblings,
    )
    assert any(f["code"] == "CONFIG_UPSELL_DISPROPORTION" for f in flags)


def test_amazon_premium_trap():
    cross_offers = [
        {"store_name": "Flipkart", "price": 30000.0, "in_stock": True},
        {"store_name": "Croma", "price": 31000.0, "in_stock": True},
    ]
    flags, rows = MarketplaceCrossAuditor.audit_stores(
        current_store="Amazon.in",
        current_price=35000.0,  # 16.6% higher than Flipkart!
        cross_offers=cross_offers,
    )
    assert any(f["code"] == "AMAZON_PREMIUM_TRAP" for f in flags)
    assert len(rows) >= 3


# ---------------------------------------------------------------------------
# 6. Real-Time Validation Pipeline Tests
# ---------------------------------------------------------------------------

def test_pre_alert_reverification():
    # Re-scrape price drift > 5% must kill alert
    valid, reason = RealtimeValidationPipeline.verify_pre_alert_freshness(
        stipulated_price=10000.0,
        live_price=11000.0,  # +10% price drift!
        in_stock=True,
        seller_changed=False,
        delivery_days=3,
    )
    assert valid is False
    assert "Live price drifted" in reason

    # Out of stock must kill alert
    valid_oos, reason_oos = RealtimeValidationPipeline.verify_pre_alert_freshness(
        stipulated_price=10000.0,
        live_price=10000.0,
        in_stock=False,
        seller_changed=False,
        delivery_days=3,
    )
    assert valid_oos is False
    assert "out of stock" in reason_oos


def test_review_sentiment_fraud_gate():
    reviews = [
        {"text": "Completely fake and counterfeit product. Damaged on arrival. Fraud seller!"},
        {"text": "Wrong item delivered in an empty box."},
        {"text": "Duplicate fake product."},
    ]
    audit = RealtimeValidationPipeline.audit_review_sentiment(reviews)
    assert audit["gate_passed"] is False
    assert audit["flagged_reviews_count"] >= 2


def test_deal_expiry_countdown():
    now = datetime.now(timezone.utc)
    future_iso = (now + timedelta(hours=2, minutes=14)).isoformat()
    res = RealtimeValidationPipeline.calculate_deal_expiry(future_iso)
    assert res["has_expiry"] is True
    assert "2h 14m" in res["countdown_text"]


# ---------------------------------------------------------------------------
# 7. User-Centric Intelligence Tests
# ---------------------------------------------------------------------------

def test_user_deal_fit_and_recommendation():
    user_prof = {
        "max_budget": 50000.0,
        "preferred_brands": ["Apple", "Sony"],
        "target_discount_pct": 15.0,
    }
    fit = UserCentricIntelligence.compute_personal_deal_fit(
        deal_price=45000.0,
        mrp=60000.0,
        brand="Apple",
        category="electronics",
        user_profile=user_prof,
    )
    assert fit["fit_score"] >= 80

    rec_wait = UserCentricIntelligence.predict_wait_vs_buy(
        current_price=55000.0,
        p_baseline=50000.0,
        historical_min=45000.0,
        trend_direction="up",
        days_to_major_sale=10,
    )
    assert rec_wait["decision"] == "WAIT"


# ---------------------------------------------------------------------------
# 8. Feedback Loop API Integration
# ---------------------------------------------------------------------------

def test_trap_feedback_api():
    client = TestClient(app)
    pid = "test_feedback_prod_99"

    # Submit feedback
    resp = client.post("/api/v1/trap-feedback", json={
        "product_id": pid,
        "feedback_type": "trap",
        "comments": "Sawtooth weekly manipulation confirmed on Amazon.",
        "user_id": "test_user_1",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "success"

    # Submit second feedback
    client.post("/api/v1/trap-feedback", json={
        "product_id": pid,
        "feedback_type": "genuine",
        "comments": "Actually was a real sale.",
        "user_id": "test_user_2",
    })

    # Get summary
    sum_resp = client.get(f"/api/v1/trap-feedback/{pid}/summary")
    assert sum_resp.status_code == 200
    sum_data = sum_resp.json()
    assert sum_data["total_votes"] >= 2
    assert sum_data["trap_votes"] >= 1
    assert sum_data["genuine_votes"] >= 1


# ---------------------------------------------------------------------------
# 9. Amazon Sponsored Link Resolution
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_amazon_sponsored_link_resolution():
    # Sponsored redirect link
    sspa_url = "https://www.amazon.in/sspa/click?ie=UTF8&spc=MTo1MDU&url=%2FApple-iPhone-15-128-GB%2Fdp%2FB0CHX1W1XY%2Fref%3Dsr_1_1"
    resolved_sspa = await resolve_url(sspa_url)
    assert resolved_sspa.is_valid is True
    assert resolved_sspa.canonical_url == "https://www.amazon.in/dp/B0CHX1W1XY"
    assert resolved_sspa.native_product_id == "B0CHX1W1XY"

    # Query param ASIN redirect
    redirect_url = "https://www.amazon.in/gp/slredirect/picassoRedirect.html/ref=pa_sp_atf_aps_sr_pg1_1?url=https%3A%2F%2Fwww.amazon.in%2Fdp%2FB0C33XXYYZ%3Ftag%3Ddeal01-21"
    resolved_red = await resolve_url(redirect_url)
    assert resolved_red.is_valid is True
    assert resolved_red.canonical_url == "https://www.amazon.in/dp/B0C33XXYYZ"
    assert resolved_red.native_product_id == "B0C33XXYYZ"
