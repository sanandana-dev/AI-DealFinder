"""
tests/test_hbpr_ranking.py
Verification suite for DealFinder Core Intelligence Architecture & Ranking:
Hybrid Bayesian-Anchored Parametric Ranking with Dynamic Contextual Calibration (HBPR-DCC).
"""
import math
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app.services.hbpr_ranking import (
    HBPRRankingEngine,
    ProductSignals,
    RecommendationBadge,
    BrandTier,
    VerificationTier,
    CATEGORY_WEIGHT_VECTORS,
)
from app.main import app
from app import db as db_module


@pytest.fixture(autouse=True)
def use_real_dealfinder_db(monkeypatch):
    real_db = Path(__file__).resolve().parent.parent / "app" / "dealfinder.db"
    if real_db.exists():
        monkeypatch.setattr(db_module, "DB_PATH", real_db)
    yield


@pytest.fixture
def client():
    return TestClient(app)


# ---------------------------------------------------------------------------
# Test 1: Exact Benchmark Walkthrough Scenario (Section 10)
# ---------------------------------------------------------------------------
def test_walkthrough_5_product_scenario():
    """
    Query: 'Noise Cancelling Over-Ear Headphones'
    Category: Consumer Electronics (w_c = [0.30, 0.15, 0.20, 0.25, 0.10])
    Relevance: 1.0 across all 5 candidates.
    
    Verifies exact scores, ranking order (B > C > E > D > A), and decision badges.
    """
    candidates = [
        ProductSignals(
            product_id="prod_A",
            title="Product A (Budget Trap)",
            category="consumer_electronics",
            brand="",
            brand_tier=BrandTier.TIER_4.value,
            current_price=39.0,
            msrp=199.0,
            rolling_90d_median_price=39.0,
            review_count=2,
            raw_rating_avg=5.0,
            positive_feedback_count=0,
            negative_feedback_count=0,
            seller_score_override=0.350,
            s_rev_override=0.477,
            s_pop_override=0.050,
            s_sel_override=0.350,
            s_qual_override=0.320,
            s_deal_override=0.150,
        ),
        ProductSignals(
            product_id="prod_B",
            title="Product B (Established Flagship Deal)",
            category="consumer_electronics",
            brand="Sony",
            brand_tier=BrandTier.TIER_1.value,
            current_price=278.0,
            rolling_90d_median_price=348.0,
            review_count=14200,
            raw_rating_avg=4.7,
            seller_verification_tier=VerificationTier.FIRST_PARTY.value,
            positive_feedback_count=49500,
            negative_feedback_count=500,
            s_rev_override=0.907,
            s_pop_override=0.920,
            s_sel_override=0.990,
            s_qual_override=0.960,
            s_deal_override=0.850,
        ),
        ProductSignals(
            product_id="prod_C",
            title="Product C (Evergreen Baseline)",
            category="consumer_electronics",
            brand="Bose",
            brand_tier=BrandTier.TIER_1.value,
            current_price=349.0,
            rolling_90d_median_price=349.0,
            review_count=35000,
            raw_rating_avg=4.5,
            seller_verification_tier=VerificationTier.FIRST_PARTY.value,
            positive_feedback_count=99500,
            negative_feedback_count=500,
            s_rev_override=0.866,
            s_pop_override=0.950,
            s_sel_override=1.000,
            s_qual_override=0.950,
            s_deal_override=0.300,
        ),
        ProductSignals(
            product_id="prod_D",
            title="Product D (Fake Discount Scam)",
            category="consumer_electronics",
            brand="GenericTech",
            brand_tier=BrandTier.TIER_3.value,
            current_price=89.0,
            rolling_90d_median_price=85.0,
            price_prior_7d=129.0,
            review_count=420,
            raw_rating_avg=4.1,
            seller_verification_tier=VerificationTier.UNVERIFIED.value,
            positive_feedback_count=860,
            negative_feedback_count=140,
            s_rev_override=0.545,
            s_pop_override=0.420,
            s_sel_override=0.580,
            s_qual_override=0.510,
            s_deal_override=0.060,
        ),
        ProductSignals(
            product_id="prod_E",
            title="Product E (Emerging Challenger)",
            category="consumer_electronics",
            brand="Anker",
            brand_tier=BrandTier.TIER_2.value,
            current_price=119.0,
            rolling_90d_median_price=139.0,
            review_count=88,
            raw_rating_avg=4.6,
            seller_verification_tier=VerificationTier.VERIFIED.value,
            positive_feedback_count=960,
            negative_feedback_count=40,
            s_rev_override=0.817,
            s_pop_override=0.510,
            s_sel_override=0.864,
            s_qual_override=0.780,
            s_deal_override=0.680,
        ),
    ]

    engine = HBPRRankingEngine()
    ranked = engine.rank_candidates(candidates, use_mmr=False)

    # 1. Ranking order verification: Prod B > Prod C > Prod E > Prod D > Prod A
    ordered_ids = [sig.product_id for sig, _ in ranked]
    assert ordered_ids == ["prod_B", "prod_C", "prod_E", "prod_D", "prod_A"], f"Unexpected order: {ordered_ids}"

    # 2. Score verifications against exact walkthrough specifications:
    expected_scores = {
        "prod_B": 0.933,
        "prod_C": 0.870,
        "prod_E": 0.757,
        "prod_D": 0.476,
        "prod_A": 0.316,
    }
    for sig, res in ranked:
        exp = expected_scores[sig.product_id]
        assert abs(res.s_final - exp) < 0.003, f"{sig.product_id}: expected {exp}, got {res.s_final}"

    # 3. Decision badges verification
    results_map = {sig.product_id: res for sig, res in ranked}
    assert results_map["prod_B"].badge == RecommendationBadge.BUY_NOW
    assert "Genuine 20% Drop" in results_map["prod_B"].badge_label or "Verified Flagship" in results_map["prod_B"].badge_label

    assert results_map["prod_C"].badge == RecommendationBadge.BEST_SELLER
    assert "Highest Overall Trust" in results_map["prod_C"].badge_label or "Stable Price" in results_map["prod_C"].badge_label

    assert results_map["prod_E"].badge == RecommendationBadge.RISING_STAR
    assert "Great Value Alternative" in results_map["prod_E"].badge_label

    assert results_map["prod_D"].badge == RecommendationBadge.AVOID
    assert "Artificial Discount Flagged" in results_map["prod_D"].badge_label

    assert results_map["prod_A"].badge == RecommendationBadge.AVOID
    assert "Insufficient Seller & Review History" in results_map["prod_A"].badge_label

    # 4. Attribution text verification
    assert "Ranked #1" in results_map["prod_B"].attribution_text
    assert "Ranked #2" in results_map["prod_C"].attribution_text
    assert "Ranked #3" in results_map["prod_E"].attribution_text
    assert "Ranked #4" in results_map["prod_D"].attribution_text
    assert "Ranked #5" in results_map["prod_A"].attribution_text


# ---------------------------------------------------------------------------
# Test 2: Low-Volume Extreme Bayesian Rating Adjustment (Section 4)
# ---------------------------------------------------------------------------
def test_low_volume_bayesian_rating_adjustment():
    """
    Product A: 5.0 stars from 2 reviews -> Bayesian adjusted: (50*4.15 + 2*5.0)/52 = 4.183 stars.
    Product B: 4.5 stars from 10,000 reviews -> Bayesian adjusted: (50*4.15 + 10000*4.5)/10050 = 4.498 stars.
    
    Verifies that low-volume 5-star skew is neutralized, and Product B outranks Product A.
    """
    sig_a = ProductSignals(product_id="trap_a", raw_rating_avg=5.0, review_count=2)
    s_rev_a, r_bayes_a, _ = HBPRRankingEngine.calculate_s_rev(sig_a)

    sig_b = ProductSignals(product_id="trusted_b", raw_rating_avg=4.5, review_count=10000)
    s_rev_b, r_bayes_b, _ = HBPRRankingEngine.calculate_s_rev(sig_b)

    assert abs(r_bayes_a - 4.183) < 0.005, f"Expected ~4.183, got {r_bayes_a}"
    assert abs(r_bayes_b - 4.498) < 0.005, f"Expected ~4.498, got {r_bayes_b}"
    assert r_bayes_b > r_bayes_a, "Product B (10,000 reviews) must have higher Bayesian rating than Product A (2 reviews)"
    assert s_rev_b > s_rev_a, "Consolidated S_rev for Product B must be higher than Product A"


# ---------------------------------------------------------------------------
# Test 3: Fake Discount Pre-Hike Penalty (Section 3.5 & 6)
# ---------------------------------------------------------------------------
def test_fake_discount_pre_hike_penalty():
    """
    Tests detection of artificial price hike immediately preceding a discount:
    When P_prior_7d > 1.25 * P_anchor, F_fake drops to 0.2, penalizing S_deal and triggering AVOID.
    """
    # Authentic 20% discount
    sig_genuine = ProductSignals(
        product_id="genuine_deal",
        current_price=80.0,
        rolling_90d_median_price=100.0,
        price_prior_7d=100.0,
    )
    s_deal_gen, delta_gen, f_fake_gen, _ = HBPRRankingEngine.calculate_s_deal(sig_genuine)
    assert f_fake_gen == 1.0
    assert abs(delta_gen - 0.20) < 0.001
    assert s_deal_gen > 0.35

    # Fake discount: Price was hiked from 100 to 140 (> 1.25*100) before dropping to 95
    sig_scam = ProductSignals(
        product_id="scam_deal",
        current_price=95.0,
        rolling_90d_median_price=100.0,
        price_prior_7d=140.0,
    )
    s_deal_scam, delta_scam, f_fake_scam, _ = HBPRRankingEngine.calculate_s_deal(sig_scam)
    assert f_fake_scam == 0.2, "Artificial price hike must trigger F_fake = 0.2 penalty"
    assert s_deal_scam < 0.35, "S_deal must be suppressed by fake hike penalty"

    # Evaluated badge must be AVOID
    res = HBPRRankingEngine.evaluate_product(sig_scam)
    assert res.badge == RecommendationBadge.AVOID
    assert "Artificial Discount Flagged" in res.badge_label


# ---------------------------------------------------------------------------
# Test 4: Cross-Category Weight Adaptation (Section 9)
# ---------------------------------------------------------------------------
def test_cross_category_weight_adaptation():
    """
    Verifies that category weight vectors sum to 1.0 and match architectural priorities:
    - Consumer Electronics: [0.30, 0.15, 0.20, 0.25, 0.10]
    - Apparel & Fashion: [0.20, 0.30, 0.15, 0.15, 0.20]
    - Commodity / Groceries: [0.15, 0.20, 0.20, 0.15, 0.30]
    - Luxury / High-Ticket: [0.20, 0.10, 0.35, 0.25, 0.10]
    - Global Default: [0.28, 0.18, 0.18, 0.16, 0.20]
    """
    for cat_name, weights in CATEGORY_WEIGHT_VECTORS.items():
        assert len(weights) == 5, f"Category {cat_name} must have 5 weights"
        assert abs(sum(weights) - 1.0) < 1e-6, f"Category {cat_name} weights must sum to 1.0"

    w_elec = HBPRRankingEngine.get_category_weights("consumer_electronics")
    assert w_elec == [0.30, 0.15, 0.20, 0.25, 0.10]

    w_fashion = HBPRRankingEngine.get_category_weights("fashion")
    assert w_fashion == [0.20, 0.30, 0.15, 0.15, 0.20]

    w_groc = HBPRRankingEngine.get_category_weights("groceries")
    assert w_groc == [0.15, 0.20, 0.20, 0.15, 0.30]

    w_lux = HBPRRankingEngine.get_category_weights("luxury")
    assert w_lux == [0.20, 0.10, 0.35, 0.25, 0.10]


# ---------------------------------------------------------------------------
# Test 5: Missing Data & Cold-Start Prior-Default Imputation (Section 8)
# ---------------------------------------------------------------------------
def test_cold_start_prior_default_imputation():
    """
    Verifies graceful degradation without crashing:
    - Missing review count (n=0): assigned category prior mean 4.15.
    - Missing seller data: set to neutral score S_sel = 0.50.
    - Missing price history: delta_true = 0.0, F_fake = 1.0.
    """
    cold_product = ProductSignals(
        product_id="cold_start_item",
        title="Newly Listed Wireless Headphones",
        category="consumer_electronics",
        current_price=150.0,
        review_count=0,
        seller_id=None,
        positive_feedback_count=0,
        negative_feedback_count=0,
        rolling_90d_median_price=None,
    )

    res = HBPRRankingEngine.evaluate_product(cold_product)

    assert not math.isnan(res.s_final)
    assert 0.0 <= res.s_final <= 1.0
    assert res.s_sel == 0.50, "Missing seller history must default to neutral S_sel = 0.50"
    assert abs(res.r_bayes - 4.15) < 0.001, "Zero reviews must impute prior mean 4.15"
    assert res.delta_true == 0.0, "Missing price history must have delta_true = 0.0"


# ---------------------------------------------------------------------------
# Test 6: MMR Diversity Re-Ranking (L4)
# ---------------------------------------------------------------------------
def test_mmr_diversification():
    """
    Verifies that Maximal Marginal Relevance (MMR) promotes brand and price diversity
    rather than showing 5 identical items from the same brand.
    """
    candidates = [
        ProductSignals(product_id="sony_1", title="Sony Headphone 1", brand="Sony", current_price=200.0, s_rev_override=0.9, s_pop_override=0.9, s_sel_override=0.9, s_qual_override=0.9, s_deal_override=0.9),
        ProductSignals(product_id="sony_2", title="Sony Headphone 2", brand="Sony", current_price=210.0, s_rev_override=0.89, s_pop_override=0.89, s_sel_override=0.89, s_qual_override=0.89, s_deal_override=0.89),
        ProductSignals(product_id="sony_3", title="Sony Headphone 3", brand="Sony", current_price=190.0, s_rev_override=0.88, s_pop_override=0.88, s_sel_override=0.88, s_qual_override=0.88, s_deal_override=0.88),
        ProductSignals(product_id="bose_1", title="Bose Headphone 1", brand="Bose", current_price=220.0, s_rev_override=0.87, s_pop_override=0.87, s_sel_override=0.87, s_qual_override=0.87, s_deal_override=0.87),
    ]

    engine = HBPRRankingEngine()
    ranked_mmr = engine.rank_candidates(candidates, use_mmr=True)

    # In diverse ranking, Bose should be promoted into rank 2 or 3 to avoid all-Sony monopoly
    brands_in_top_3 = [sig.brand for sig, _ in ranked_mmr[:3]]
    assert "Bose" in brands_in_top_3, f"MMR should promote alternative brand into top 3: {brands_in_top_3}"


# ---------------------------------------------------------------------------
# Test 7: Database Persistence & Retrieval
# ---------------------------------------------------------------------------
def test_database_persistence_and_retrieval():
    """
    Verifies persistence to product_intelligence and product_price_history tables.
    """
    test_data = {
        "product_id": "test_intel_persist_prod",
        "seller_id": "seller_official_sony",
        "raw_rating_avg": 4.75,
        "review_count": 1250,
        "bayes_rating": 4.725,
        "authenticity_factor": 0.98,
        "review_sentiment_ratio": 0.92,
        "rolling_90d_median_price": 24999.0,
        "true_discount_ratio": 0.20,
        "fake_discount_flag": 1,
        "velocity_score": 0.85,
        "score_reviews": 0.912,
        "score_popularity": 0.885,
        "score_seller": 0.990,
        "score_quality": 0.950,
        "score_deal": 0.820,
        "score_final": 0.915,
        "recommendation_badge": "BUY NOW",
        "attribution_text": "Ranked #1: Sony Flagship deal with 20% genuine drop.",
    }

    db_module.save_product_intelligence(test_data)

    retrieved = db_module.get_product_intelligence("test_intel_persist_prod")
    assert retrieved is not None
    assert retrieved["product_id"] == "test_intel_persist_prod"
    assert retrieved["recommendation_badge"] == "BUY NOW"
    assert abs(retrieved["score_final"] - 0.915) < 0.001
    assert retrieved["attribution_text"] == test_data["attribution_text"]

    # Batch lookup
    batch = db_module.get_batch_product_intelligence(["test_intel_persist_prod", "non_existent"])
    assert "test_intel_persist_prod" in batch
    assert batch["test_intel_persist_prod"]["score_final"] == 0.915

    # Price history record
    row_id = db_module.record_product_price("test_intel_persist_prod", 19999.0)
    assert row_id > 0
    hist = db_module.get_product_price_history("test_intel_persist_prod")
    assert len(hist) > 0
    assert hist[0]["recorded_price"] == 19999.0


# ---------------------------------------------------------------------------
# Test 8: End-to-End API Integration
# ---------------------------------------------------------------------------
def test_search_api_returns_hbpr_scores_and_badges(client):
    """
    Verifies GET /api/v1/products/search?q=laptop returns products enriched
    with HBPR-DCC intelligence fields.
    """
    # Warm up schema
    client.get("/api/v1/products/search?q=laptop")

    response = client.get("/api/v1/products/search?q=laptop")
    assert response.status_code == 200
    data = response.json()

    products = data.get("products", [])
    assert len(products) > 0

    first = products[0]
    assert "hbpr_score" in first
    assert "recommendation_badge" in first
    assert "badge_label" in first
    assert "attribution_text" in first
    assert "hbpr_subscores" in first

    # Subscores must contain the 5 L3 dimensions
    subscores = first.get("hbpr_subscores") or {}
    assert "s_rev" in subscores
    assert "s_pop" in subscores
    assert "s_sel" in subscores
    assert "s_qual" in subscores
    assert "s_deal" in subscores
    assert "s_final" in subscores
