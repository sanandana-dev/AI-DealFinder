"""
Comprehensive unit tests for the 90-Day Empirical Deal Score Engine.
Tests cover:
- All 20 mandatory test cases from Section 16
- Mathematical validation fixtures from Section 17
- Edge cases, division-by-zero protection, and deterministic guarantees.
"""

from datetime import datetime, timedelta, timezone
import math
import pytest

from app.empirical_scorer import (
    BUY_DISTANCE_FROM_MIN,
    CONFIDENCE_HIGH_THRESHOLD,
    CONFIDENCE_LOW_THRESHOLD,
    CONFIDENCE_MEDIUM_THRESHOLD,
    DEAL_SCORE_AVOID_THRESHOLD,
    DEAL_SCORE_BUY_THRESHOLD,
    MIN_CONFIDENCE_SCORE,
    MIN_OBSERVATION_DAYS,
    ConfidenceLevel,
    PriceObservation,
    Recommendation,
    calculate_empirical_deal_score,
    compute_confidence_score,
    compute_cross_store_score,
    compute_distribution_stats,
    compute_historical_position_score,
    compute_reference_price_integrity,
    is_same_product_variant,
)
from app.models import Availability, NormalizedOffer, NormalizedSpecs


def calculate_quantiles(prices):
    """Helper to extract (Q1, median, Q3) from distribution stats."""
    _, q1, median, q3, _ = compute_distribution_stats(prices)
    return q1, median, q3


def make_history(prices, base_date=None, store_prefix="store"):
    """Helper to generate price observations spaced 1 day apart."""
    if base_date is None:
        base_date = datetime.now(timezone.utc)
    obs = []
    for i, p in enumerate(prices):
        obs.append(
            PriceObservation(
                price=float(p),
                observed_at=base_date - timedelta(days=len(prices) - 1 - i),
                store_id=f"{store_prefix}_{(i % 3) + 1}",
                in_stock=True,
            )
        )
    return obs


# =====================================================================
# SECTION 16: 20 MANDATORY UNIT TESTS
# =====================================================================

def test_01_current_price_at_historical_minimum():
    """TEST 1: Current price exactly at historical minimum."""
    # 20 observation days, median 100, min 80, current 80
    prices = [80] + [90, 95, 100, 105, 110] * 3 + [100, 100]
    observations = make_history(prices)
    res = calculate_empirical_deal_score(
        current_price=80.0,
        observations=observations,
        competitor_prices=[80.0, 85.0],
        advertised_list_price=105.0,
    )
    assert res.subscores.historical_position == 100.0
    assert res.subscores.cross_store_competitiveness == 100.0
    assert res.deal_score >= DEAL_SCORE_BUY_THRESHOLD
    assert res.recommendation == Recommendation.BUY


def test_02_current_price_equal_to_median():
    """TEST 2: Current price equal to median."""
    prices = [80, 85, 90, 95, 100, 105, 110, 115, 120] * 2
    observations = make_history(prices)
    res = calculate_empirical_deal_score(
        current_price=100.0,
        observations=observations,
        competitor_prices=[100.0],
        advertised_list_price=100.0,
    )
    assert abs(res.subscores.historical_position - 50.0) < 1e-3
    assert res.evidence.price_delta_vs_median_pct == 0.0


def test_03_current_price_above_q3():
    """TEST 3: Current price above Q3 MUST produce AVOID verdict."""
    prices = [80, 85, 90, 95, 100, 105, 110, 115, 120] * 2
    observations = make_history(prices)
    # Q3 is approx 110. Let current price be 118 > Q3
    res = calculate_empirical_deal_score(
        current_price=118.0,
        observations=observations,
        competitor_prices=[118.0],
    )
    assert res.recommendation == Recommendation.AVOID
    assert "75th percentile" in res.summary_rationale or "above" in res.summary_rationale.lower()


def test_04_current_price_3_percent_above_historical_minimum():
    """TEST 4: Current price 3% above historical minimum (within BUY threshold)."""
    # min is 100, current is 103 (exact 1.03x bound)
    prices = [100] * 5 + [120] * 5 + [140] * 5 + [160] * 5
    observations = make_history(prices)
    res = calculate_empirical_deal_score(
        current_price=103.0,
        observations=observations,
        competitor_prices=[103.0],
        advertised_list_price=130.0,
    )
    assert 103.0 <= res.evidence.historical_min_90d * BUY_DISTANCE_FROM_MIN + 1e-6
    assert res.recommendation == Recommendation.BUY


def test_05_current_price_more_than_3_percent_above_historical_minimum():
    """TEST 5: Current price more than 3% above historical minimum (cannot be BUY)."""
    # min is 100, current is 105 (5% above min)
    prices = [100] * 5 + [120] * 5 + [140] * 5 + [160] * 5
    observations = make_history(prices)
    res = calculate_empirical_deal_score(
        current_price=105.0,
        observations=observations,
        competitor_prices=[105.0],
        advertised_list_price=130.0,
    )
    assert res.recommendation != Recommendation.BUY
    assert res.recommendation == Recommendation.WAIT


def test_06_no_cross_store_data():
    """TEST 6: No cross-store data - does not fabricate comparison."""
    prices = [90, 95, 100, 105, 110] * 4
    observations = make_history(prices, store_prefix="single_store")
    # Empty competitor list
    res = calculate_empirical_deal_score(
        current_price=95.0,
        observations=observations,
        competitor_prices=[],
    )
    assert res.subscores.cross_store_competitiveness == 100.0
    assert res.evidence.market_min_price is None


def test_07_multiple_stores():
    """TEST 7: Multiple stores compare against marketMinPrice."""
    prices = [100] * 20
    observations = make_history(prices)
    # Competitor offers: [90, 100, 110]. Lowest is 90. Current is 100.
    # premium = (100 - 90)/90 = 0.1111
    # cross store = 100 - (0.1111 * 100 * 5) = 100 - 55.55 = 44.44
    res = calculate_empirical_deal_score(
        current_price=100.0,
        observations=observations,
        competitor_prices=[90.0, 100.0, 110.0],
    )
    assert res.evidence.market_min_price == 90.0
    assert abs(res.subscores.cross_store_competitiveness - 44.44) < 1.0


def test_08_duplicate_store_entries():
    """TEST 8: Duplicate store entries correctly aggregate to unique store count."""
    # 20 observations, all from store_A
    now = datetime.now(timezone.utc)
    obs = [
        PriceObservation(price=100.0, observed_at=now - timedelta(days=i), store_id="store_A")
        for i in range(20)
    ]
    res = calculate_empirical_deal_score(current_price=100.0, observations=obs)
    # k = 1 store, confidence score = sqrt(20/90) * (1/3) ≈ 0.4714 * 0.3333 ≈ 0.157
    assert res.confidence_score < 0.20
    # Because confidence < 0.40, verdict is INSUFFICIENT_DATA
    assert res.recommendation == Recommendation.INSUFFICIENT_DATA


def test_09_less_than_14_observation_days():
    """TEST 9: Less than 14 observation days -> INSUFFICIENT_DATA."""
    prices = [100.0] * 10  # Only 10 days
    observations = make_history(prices)
    res = calculate_empirical_deal_score(current_price=100.0, observations=observations)
    assert res.recommendation == Recommendation.INSUFFICIENT_DATA
    assert res.deal_score is None  # Never return a fake 50 score
    assert "reliable historical observations" in res.summary_rationale


def test_10_90_days_of_data():
    """TEST 10: 90 days of data and 3 stores -> full confidence (1.0)."""
    prices = [100.0] * 90
    observations = make_history(prices)
    res = calculate_empirical_deal_score(
        current_price=100.0,
        observations=observations,
        competitor_prices=[100.0],
    )
    assert res.confidence_score == 1.0
    assert res.confidence_level == ConfidenceLevel.HIGH


def test_11_data_older_than_90_days():
    """TEST 11: Data older than 90 days is strictly filtered out."""
    now = datetime.now(timezone.utc)
    # 10 recent observations (within 90 days) + 20 old observations (100 days ago)
    obs_recent = [
        PriceObservation(price=100.0, observed_at=now - timedelta(days=i), store_id=f"store_{i%3}")
        for i in range(10)
    ]
    obs_old = [
        PriceObservation(price=50.0, observed_at=now - timedelta(days=100 + i), store_id=f"store_{i%3}")
        for i in range(20)
    ]
    total_obs = obs_recent + obs_old
    res = calculate_empirical_deal_score(current_price=100.0, observations=total_obs)
    # Filtered window should only have 10 observation days -> INSUFFICIENT_DATA
    assert res.evidence.observation_days == 10
    assert res.recommendation == Recommendation.INSUFFICIENT_DATA


def test_12_invalid_zero_negative_prices():
    """TEST 12: Invalid, zero, and negative prices are ignored."""
    now = datetime.now(timezone.utc)
    valid_obs = [
        PriceObservation(price=100.0, observed_at=now - timedelta(days=i), store_id=f"store_{i%3}")
        for i in range(15)
    ]
    corrupt_obs = [
        PriceObservation(price=0.0, observed_at=now - timedelta(days=1), store_id="s1"),
        PriceObservation(price=-50.0, observed_at=now - timedelta(days=2), store_id="s2"),
        PriceObservation(price=float("nan"), observed_at=now - timedelta(days=3), store_id="s3"),
    ]
    res = calculate_empirical_deal_score(current_price=100.0, observations=valid_obs + corrupt_obs)
    assert res.evidence.historical_min_90d == 100.0
    assert res.evidence.observation_days == 15


def test_13_all_historical_prices_identical():
    """TEST 13: All historical prices identical -> zero division protected."""
    prices = [100.0] * 30
    observations = make_history(prices)
    res = calculate_empirical_deal_score(current_price=100.0, observations=observations)
    assert res.evidence.historical_min_90d == 100.0
    assert res.evidence.historical_max_90d == 100.0
    assert res.evidence.rolling_median_90d == 100.0
    assert res.subscores.historical_position == 50.0
    assert not math.isnan(res.deal_score)


def test_14_q3_equals_median():
    """TEST 14: Q3 == median -> zero division protected when currentPrice > median."""
    # 20 observations where 75% are 100, and 25% are 90
    # Q1=90, Median=100, Q3=100
    prices = [90] * 5 + [100] * 15
    observations = make_history(prices)
    res = calculate_empirical_deal_score(
        current_price=110.0,
        observations=observations,
    )
    assert res.evidence.rolling_median_90d == 100.0
    assert res.evidence.q3 == 100.0
    # H(p) handles q3 - median = 0 with epsilon without ZeroDivisionError
    assert res.subscores.historical_position == 0.0
    assert res.recommendation == Recommendation.AVOID


def test_15_missing_advertised_list_price():
    """TEST 15: Missing advertised list price yields calibrated neutral R(p) = 50.0."""
    prices = [100.0] * 20
    observations = make_history(prices)
    res = calculate_empirical_deal_score(
        current_price=100.0,
        observations=observations,
        advertised_list_price=None,
    )
    assert res.subscores.reference_price_integrity == 50.0
    assert res.evidence.is_msrp_verified is False


def test_16_highly_inflated_advertised_list_price():
    """TEST 16: Highly inflated advertised list price (> 60% over median) -> R(p) = 10.0."""
    prices = [100.0] * 20
    observations = make_history(prices)
    # Median is 100. Advertised list price is 170 (70% inflation > 60%)
    res = calculate_empirical_deal_score(
        current_price=100.0,
        observations=observations,
        advertised_list_price=170.0,
    )
    assert res.subscores.reference_price_integrity == 10.0


def test_17_exact_same_sku_across_stores():
    """TEST 17: Exact same SKU across stores match product identity."""
    specs1 = NormalizedSpecs(brand="Apple", model="iPhone 15", storage="128GB", ram="6GB")
    specs2 = NormalizedSpecs(brand="Apple", model="iPhone 15", storage="128GB", ram="6GB")
    assert is_same_product_variant(specs1, specs2) is True


def test_18_different_variants_must_not_be_compared():
    """TEST 18: Different variants (storage, RAM) must NOT be compared."""
    specs_base = NormalizedSpecs(brand="Apple", model="iPhone 15", storage="128GB", ram="6GB")
    specs_diff_storage = NormalizedSpecs(brand="Apple", model="iPhone 15", storage="256GB", ram="6GB")
    specs_diff_ram = NormalizedSpecs(brand="Apple", model="iPhone 15", storage="128GB", ram="8GB")
    specs_diff_condition = NormalizedSpecs(brand="Apple", model="iPhone 15", storage="128GB", condition="refurbished")

    assert is_same_product_variant(specs_base, specs_diff_storage) is False
    assert is_same_product_variant(specs_base, specs_diff_ram) is False
    assert is_same_product_variant(specs_base, specs_diff_condition) is False


def test_19_insufficient_data_never_produces_misleading_verdict():
    """TEST 19: INSUFFICIENT_DATA never produces a fake 50 or BUY/WAIT/AVOID."""
    prices = [100.0] * 5  # Only 5 days
    observations = make_history(prices)
    res = calculate_empirical_deal_score(current_price=90.0, observations=observations)
    assert res.recommendation == Recommendation.INSUFFICIENT_DATA
    assert res.deal_score is None
    assert res.recommendation not in (Recommendation.BUY, Recommendation.WAIT, Recommendation.AVOID)


def test_20_deterministic_output_for_identical_inputs():
    """TEST 20: Engine is 100% deterministic for identical inputs."""
    prices = [85, 90, 95, 100, 105, 110] * 4
    observations = make_history(prices)
    res1 = calculate_empirical_deal_score(
        current_price=88.0,
        observations=observations,
        competitor_prices=[88.0, 92.0],
        advertised_list_price=110.0,
    )
    res2 = calculate_empirical_deal_score(
        current_price=88.0,
        observations=observations,
        competitor_prices=[88.0, 92.0],
        advertised_list_price=110.0,
    )
    assert res1.deal_score == res2.deal_score
    assert res1.subscores.historical_position == res2.subscores.historical_position
    assert res1.subscores.cross_store_competitiveness == res2.subscores.cross_store_competitiveness
    assert res1.subscores.reference_price_integrity == res2.subscores.reference_price_integrity
    assert res1.confidence_score == res2.confidence_score
    assert res1.recommendation == res2.recommendation


# =====================================================================
# SECTION 17: MATHEMATICAL VALIDATION ON KNOWN FIXTURES
# =====================================================================

def test_section_17_fixture_1_all_identical():
    """Mathematical validation for fixture: [100, 100, 100, 100, 100]."""
    prices = [100.0, 100.0, 100.0, 100.0, 100.0]
    q1, median, q3 = calculate_quantiles(prices)
    assert q1 == 100.0
    assert median == 100.0
    assert q3 == 100.0

    h_score = compute_historical_position_score(100.0, median_90d=100.0, min_90d=100.0, q3=100.0)
    assert h_score == 50.0

    m_score, market_min = compute_cross_store_score(100.0, [100.0])
    assert m_score == 100.0
    assert market_min == 100.0

    r_score = compute_reference_price_integrity(100.0, median_90d=100.0)
    assert r_score == 100.0


def test_section_17_fixture_2_step_5():
    """Mathematical validation for fixture: [90, 95, 100, 105, 110]."""
    prices = [90.0, 95.0, 100.0, 105.0, 110.0]
    q1, median, q3 = calculate_quantiles(prices)
    assert median == 100.0
    assert q1 == 95.0
    assert q3 == 105.0

    # At median (100):
    h_at_median = compute_historical_position_score(100.0, median_90d=100.0, min_90d=90.0, q3=105.0)
    assert h_at_median == 50.0

    # At min (90):
    h_at_min = compute_historical_position_score(90.0, median_90d=100.0, min_90d=90.0, q3=105.0)
    assert h_at_min == 100.0

    # At 95 (halfway down to min):
    # H = 50 + 50 * (5/10)^0.85 ≈ 50 + 50 * 0.55478 ≈ 77.74
    h_at_95 = compute_historical_position_score(95.0, median_90d=100.0, min_90d=90.0, q3=105.0)
    assert abs(h_at_95 - 77.74) < 0.05

    # At Q3 (105):
    # H = 50 - 50 * (5/5) = 0.0
    h_at_105 = compute_historical_position_score(105.0, median_90d=100.0, min_90d=90.0, q3=105.0)
    assert h_at_105 == 0.0


def test_section_17_fixture_3_step_10():
    """Mathematical validation for fixture: [80, 90, 100, 110, 120]."""
    prices = [80.0, 90.0, 100.0, 110.0, 120.0]
    q1, median, q3 = calculate_quantiles(prices)
    assert median == 100.0
    assert q1 == 90.0
    assert q3 == 110.0

    # Test Reference Price Integrity curve:
    # If list price is 110 (10% inflation) -> 100.0
    assert compute_reference_price_integrity(110.0, median_90d=100.0) == 100.0
    # If list price is 135 (35% inflation):
    # R = 100 - 100 * ((0.35 - 0.10) / 0.50) = 100 - 100 * (0.25 / 0.50) = 50.0
    assert abs(compute_reference_price_integrity(135.0, median_90d=100.0) - 50.0) < 1e-4
    # If list price is 160 (60% inflation) -> 0 clamped to 10
    assert compute_reference_price_integrity(160.0, median_90d=100.0) == 10.0
    # If list price is 180 (> 60% inflation) -> 10.0
    assert compute_reference_price_integrity(180.0, median_90d=100.0) == 10.0


def test_historical_floor_outlier_safeguard():
    """Test that outlier scraping glitches (e.g. ₹89 vs typical ₹800-₹1000) are filtered from floor."""
    prices = [89.0, 800.0, 820.0, 850.0, 900.0, 920.0, 950.0, 1000.0]
    min_p, q1, med, q3, max_p = compute_distribution_stats(prices)
    # Q1 ~ 815, Q3 ~ 935, IQR ~ 120, lower fence = 815 - 180 = 635.
    # 89.0 is well below 635 and should be excluded from min_p.
    assert min_p == 800.0
    assert max_p == 1000.0
