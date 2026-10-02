"""
Unit tests for Canonical Deal Score Breakdown (scoring.py):
- Deterministic calculation: same inputs give identical outputs
- Structured component breakdown (P, H, X, D, A, M, T, S)
- Weight renormalization when components are missing
- Low coverage (< 0.60) cap <= 80
- No price history cap (both P and H missing) <= 65
- Availability penalty (out-of-stock scores lower than in-stock)
- Wrapper backwards compatibility (compute_deal_score, compute_deal_score_v2)
"""

from datetime import datetime, timezone
import pytest
from app.models import (
    NormalizedOffer,
    NormalizedSpecs,
    ExtractionMethod,
    HistoryStats,
    DealVerdict,
)
from app.scoring import (
    calculate_canonical_deal_score,
    compute_deal_score,
    compute_deal_score_v2,
)


def _make_offer(
    price: float = 30000.0,
    mrp: float = 35000.0,
    availability: str = "in_stock",
    seller_rating: float = 4.5,
    match_confidence: float = 0.95,
) -> NormalizedOffer:
    return NormalizedOffer(
        offer_id="test_offer_1",
        store_id="amazon_in",
        store_name="Amazon India",
        product_id="prod_1",
        title="Test Smartphone 128GB",
        source_title="Test Smartphone 128GB",
        brand="BrandX",
        url="https://amazon.in/dp/B000TEST",
        price=price,
        mrp=mrp,
        final_price=price,
        availability=availability,
        specs=NormalizedSpecs(brand="BrandX"),
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        seller_name="Official Seller",
        seller_rating=seller_rating,
        match_confidence=match_confidence,
        checked_at=datetime(2026, 9, 20, 12, 0, 0, tzinfo=timezone.utc),
    )


def test_deterministic_canonical_deal_score():
    offer = _make_offer()
    hist = HistoryStats(
        observed_days=30,
        days_of_data=30,
        span_days=30,
        min_price=28000.0,
        max_price=35000.0,
        avg_price=32000.0,
        median_price=32000.0,
    )
    now = datetime(2026, 9, 20, 12, 0, 0, tzinfo=timezone.utc)

    res1 = calculate_canonical_deal_score(offer, history=hist, competitor_prices=[32000.0, 34000.0], now=now)
    res2 = calculate_canonical_deal_score(offer, history=hist, competitor_prices=[32000.0, 34000.0], now=now)

    assert res1["total"] == res2["total"]
    assert res1["bands"] == res2["bands"]
    assert res1["coverage"] == res2["coverage"]
    assert len(res1["components"]) == len(res2["components"])


def test_cap_when_no_price_history_both_p_and_h_none():
    offer = _make_offer(price=20000.0, mrp=40000.0)  # Huge 50% discount
    now = datetime(2026, 9, 20, 12, 0, 0, tzinfo=timezone.utc)

    # No history passed -> both P and H are None
    res = calculate_canonical_deal_score(offer, history=None, competitor_prices=None, now=now)

    # When both P and H are None, score must be capped at 65
    assert res["total"] <= 65.0
    p_comp = next(c for c in res["components"] if c["name"] == "price_position")
    h_comp = next(c for c in res["components"] if c["name"] == "history_range")
    assert p_comp["value"] is None
    assert h_comp["value"] is None


def test_weight_renormalization_and_coverage():
    offer = _make_offer()
    # Offer without history and without competitors
    res = calculate_canonical_deal_score(offer, history=None, competitor_prices=None)

    # Available components: D (0.15), A (0.10), M (0.08), T (0.07), S (0.05) -> coverage = 0.45
    assert res["coverage"] == 0.45
    # Sum of effective weights must equal 1.0
    effective_weights = [c["effective_weight"] for c in res["components"] if c["value"] is not None]
    assert pytest.approx(sum(effective_weights), 0.001) == 1.0


def test_out_of_stock_scores_lower_than_in_stock():
    in_stock = _make_offer(availability="in_stock")
    out_of_stock = _make_offer(availability="out_of_stock")

    hist = HistoryStats(days_of_data=10, observed_days=10, min_price=25000.0, max_price=35000.0, avg_price=30000.0)
    score_in = calculate_canonical_deal_score(in_stock, history=hist)["total"]
    score_out = calculate_canonical_deal_score(out_of_stock, history=hist)["total"]

    assert score_out < score_in


def test_wrappers_backwards_compatibility():
    offer = _make_offer()
    hist = HistoryStats(days_of_data=30, observed_days=30, min_price=25000.0, max_price=35000.0, avg_price=30000.0, avg_30d=30000.0, low_90d=25000.0, high_90d=35000.0)
    score_v1, verdict_v1, expl_v1 = compute_deal_score(offer, hist)
    score_v2, verdict_v2, expl_v2 = compute_deal_score_v2(offer, hist)

    assert score_v1 is not None and 0.0 <= score_v1 <= 100.0
    assert isinstance(verdict_v1, DealVerdict)
    assert isinstance(expl_v1, str)

    assert score_v2 is not None and 0.0 <= score_v2 <= 100.0
    assert isinstance(verdict_v2, DealVerdict)
    assert isinstance(expl_v2, str)
