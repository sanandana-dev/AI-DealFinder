from datetime import datetime, timezone

from app.models import (
    Availability,
    ExtractionMethod,
    HistoryStats,
    NormalizedOffer,
    NormalizedSpecs,
)
from app.scoring import compute_confidence, compute_deal_score, detect_fake_discount


def make_offer(price, mrp, availability=Availability.IN_STOCK, match_confidence=0.95, minutes_old=5):
    return NormalizedOffer(
        offer_id="x",
        store_id="techbazaar",
        store_name="TechBazaar",
        url="https://techbazaar.teststore.in/p",
        source_title="Test product",
        price=price,
        mrp=mrp,
        final_price=price,
        availability=availability,
        specs=NormalizedSpecs(brand="Acme"),
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        match_confidence=match_confidence,
        checked_at=datetime.now(timezone.utc),
    )


def test_fake_discount_flagged_when_price_above_30d_average():
    # MRP 80,000, "sale" price 60,000 (25% off), but 30d avg is 58,000 ->
    # current price is actually HIGHER than the recent average.
    history = HistoryStats(days_of_data=90, avg_30d=58000, avg_90d=59000, low_90d=57000, high_90d=62000)
    flag = detect_fake_discount(60000, 80000, history)
    assert flag.is_fake_discount is True
    assert flag.advertised_discount_pct == 25.0


def test_genuine_discount_not_flagged():
    history = HistoryStats(days_of_data=90, avg_30d=63500, avg_90d=64000, low_90d=57999, high_90d=68000)
    flag = detect_fake_discount(58999, 79900, history)
    assert flag.is_fake_discount is False


def test_no_mrp_means_no_discount_claim():
    history = HistoryStats(days_of_data=90, avg_30d=63500, avg_90d=64000, low_90d=57999, high_90d=68000)
    flag = detect_fake_discount(58999, None, history)
    assert flag.is_fake_discount is False
    assert flag.advertised_discount_pct == 0.0


def test_deal_score_stays_within_bounds():
    history = HistoryStats(days_of_data=90, avg_30d=63500, avg_90d=64000, low_90d=57999, high_90d=68000)
    for price in [10, 57999, 63500, 100000, 999999]:
        offer = make_offer(price, price * 1.3)
        confidence = compute_confidence(offer)
        score, verdict, _ = compute_deal_score(offer, history, confidence)
        assert 0.0 <= score <= 100.0


def test_insufficient_history_caps_verdict_below_excellent():
    history = HistoryStats(days_of_data=0)  # no history at all
    offer = make_offer(100, 150)
    confidence = compute_confidence(offer)
    score, verdict, explanation = compute_deal_score(offer, history, confidence)
    assert verdict.value in ("INSUFFICIENT_DATA", "NOT_A_GREAT_DEAL")
    assert score is None
    assert "history" in explanation.lower() or "informational" in explanation.lower()


def test_cold_product_epistemic_state_decoupling():
    # Cold product with 5 days of history (under 14 day threshold)
    # e.g., Aula F2023 gaming keyboard at ₹899 vs ₹2,999 MRP
    history = HistoryStats(days_of_data=5, avg_30d=1200, low_90d=899, high_90d=2999)
    offer = make_offer(899, 2999)
    confidence = compute_confidence(offer)
    score_out = compute_deal_score(offer, history, confidence)
    assert score_out.score is None
    assert score_out.verdict.value == "INSUFFICIENT_DATA"
    assert score_out.empirical.recommendation.value == "INSUFFICIENT_DATA"
    assert score_out.empirical.deal_score is None
    assert score_out.empirical.subscores.historical_position is None
    assert score_out.empirical.evidence.required_days_threshold == 14
    assert score_out.empirical.evidence.rolling_median_90d is None
    assert score_out.empirical.recommendation.value != "WAIT"


def test_out_of_stock_offer_scores_lower_than_in_stock_at_same_price():
    history = HistoryStats(days_of_data=90, avg_30d=63500, avg_90d=64000, low_90d=57999, high_90d=68000)
    in_stock = make_offer(58999, 79900, availability=Availability.IN_STOCK)
    out_of_stock = make_offer(58999, 79900, availability=Availability.OUT_OF_STOCK)
    c1 = compute_confidence(in_stock)
    c2 = compute_confidence(out_of_stock)
    s1, _, _ = compute_deal_score(in_stock, history, c1)
    s2, _, _ = compute_deal_score(out_of_stock, history, c2)
    assert s1 > s2
