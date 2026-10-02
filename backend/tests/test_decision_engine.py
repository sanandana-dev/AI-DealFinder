"""
Unit tests for Decision Engine (decision_engine.py):
- Precedence order: Rule 0 (UNAVAILABLE) -> Rule 1 (AVOID) -> Rule 2 (WAIT) -> Rule 3 (BUY NOW) -> Rule 4 (Default WAIT)
- AVOID triggers: A1 (better alternative), A2 (near peak), A3 (>=2 warnings), A4 (low rating at volume)
- Confirm "merely expensive" is NEVER AVOID
- WAIT triggers: W1 (OOS), W2 (103-108% avg), W3 (falling trend), W4 (1 warning), W5 (insufficient evidence), W6 (score 50-69.9)
- BUY NOW triggers: B1 (history-backed), B2 (cross-store cheapest with capped confidence)
- Confidence bounds (5..95, capped at 50 if observed_days < 3)
"""

import pytest
from app.models import Availability
from app.services.decision_engine import evaluate_decision, calculate_confidence, determine_evidence_level


def test_rule_0_unavailable():
    # Price is None
    res_none = evaluate_decision(
        current_price=None,
        current_mrp=1000.0,
        availability=Availability.IN_STOCK,
        deal_score=None,
        history_windows={},
        history_scope="none",
        mrp_findings=[],
        other_same_offers=[]
    )
    assert res_none["decision"] == "UNAVAILABLE"

    # Price exceeds sanity threshold > 10,000,000
    res_high = evaluate_decision(
        current_price=12000000.0,
        current_mrp=15000000.0,
        availability=Availability.IN_STOCK,
        deal_score=50.0,
        history_windows={},
        history_scope="none",
        mrp_findings=[],
        other_same_offers=[]
    )
    assert res_high["decision"] == "UNAVAILABLE"

    # MRP > 10x price
    res_mrp = evaluate_decision(
        current_price=1000.0,
        current_mrp=15000.0,
        availability=Availability.IN_STOCK,
        deal_score=50.0,
        history_windows={},
        history_scope="none",
        mrp_findings=[],
        other_same_offers=[]
    )
    assert res_mrp["decision"] == "UNAVAILABLE"


def test_rule_1_avoid_a1_better_alternative():
    # Listing price 10000. Other store has same product for 8000 (80% <= 85% and diff 2000 >= 500)
    alt = [
        {
            "store_id": "flipkart",
            "store_name": "Flipkart",
            "state": "AVAILABLE",
            "match_class": "SAME",
            "match_confidence": 0.95,
            "price": 8000.0
        }
    ]
    res = evaluate_decision(
        current_price=10000.0,
        current_mrp=12000.0,
        availability=Availability.IN_STOCK,
        deal_score=45.0,
        history_windows={"30d": {"observed_days": 10, "avg": 10000.0, "sufficient": True}},
        history_scope="store",
        mrp_findings=[],
        other_same_offers=alt
    )
    assert res["decision"] == "AVOID"
    assert any("Flipkart" in r["text"] and "saves INR 2,000" in r["text"] for r in res["reasons"])


def test_rule_1_avoid_a2_buying_near_peak():
    # observed_days >= 14, price 10000, 90d high 10200 (price >= 97% of high), 30d avg 9000 (price >= 105% of avg)
    windows = {
        "30d": {"observed_days": 20, "avg": 9000.0, "sufficient": True},
        "90d": {"observed_days": 20, "high": 10200.0, "low": 8500.0, "sufficient": True}
    }
    res = evaluate_decision(
        current_price=10000.0,
        current_mrp=11000.0,
        availability=Availability.IN_STOCK,
        deal_score=40.0,
        history_windows=windows,
        history_scope="store",
        mrp_findings=[],
        other_same_offers=[]
    )
    assert res["decision"] == "AVOID"
    assert any("near the 90-day high" in r["text"] for r in res["reasons"])


def test_rule_1_avoid_a3_repeated_unusual_pricing():
    # 2 warning findings
    findings = [
        {"code": "MRP_INCREASE", "severity": "warning", "message": "MRP jumped"},
        {"code": "UNUSUAL_PRICE_MRP_COMBO", "severity": "warning", "message": "Strange pattern"}
    ]
    res = evaluate_decision(
        current_price=30000.0,
        current_mrp=45000.0,
        availability=Availability.IN_STOCK,
        deal_score=50.0,
        history_windows={"30d": {"observed_days": 14, "avg": 30000.0, "sufficient": True}},
        history_scope="store",
        mrp_findings=findings,
        other_same_offers=[]
    )
    assert res["decision"] == "AVOID"


def test_rule_1_avoid_a4_low_rating_at_volume():
    # rating 2.5 with 250 reviews
    res = evaluate_decision(
        current_price=2000.0,
        current_mrp=3000.0,
        availability=Availability.IN_STOCK,
        deal_score=75.0,
        history_windows={"30d": {"observed_days": 14, "avg": 2500.0, "sufficient": True}},
        history_scope="store",
        mrp_findings=[],
        other_same_offers=[],
        product_rating=2.5,
        review_count=250
    )
    assert res["decision"] == "AVOID"
    assert any("low customer satisfaction" in r["text"] for r in res["reasons"])


def test_merely_expensive_is_never_avoid():
    # Product is expensive (e.g. 106% of avg, no AVOID triggers). Must be WAIT, never AVOID!
    windows = {
        "30d": {"observed_days": 10, "avg": 10000.0, "sufficient": True},
        "90d": {"observed_days": 10, "high": 12000.0, "low": 9000.0, "sufficient": True}
    }
    res = evaluate_decision(
        current_price=10500.0,  # 105% of avg, but only 87.5% of high -> does NOT fire A2
        current_mrp=12000.0,
        availability=Availability.IN_STOCK,
        deal_score=55.0,
        history_windows=windows,
        history_scope="store",
        mrp_findings=[],
        other_same_offers=[]
    )
    assert res["decision"] == "WAIT"


def test_rule_2_wait_triggers():
    # W1: Out of stock
    res_oos = evaluate_decision(
        current_price=10000.0,
        current_mrp=12000.0,
        availability=Availability.OUT_OF_STOCK,
        deal_score=85.0,
        history_windows={"30d": {"observed_days": 14, "avg": 12000.0, "sufficient": True}},
        history_scope="store",
        mrp_findings=[],
        other_same_offers=[]
    )
    assert res_oos["decision"] == "WAIT"
    assert any("out of stock" in r["text"] for r in res_oos["reasons"])

    # W5: Insufficient evidence (observed_days < 3, no other store)
    res_ins = evaluate_decision(
        current_price=10000.0,
        current_mrp=12000.0,
        availability=Availability.IN_STOCK,
        deal_score=75.0,
        history_windows={"30d": {"observed_days": 1, "sufficient": False}},
        history_scope="none",
        mrp_findings=[],
        other_same_offers=[]
    )
    assert res_ins["decision"] == "WAIT"
    assert any("Not enough history or comparison data to judge yet." in r["text"] for r in res_ins["reasons"])


def test_rule_3_buy_now_b1_history_backed():
    # score 82, no warnings, 14 days, price 28000 <= 97% of 30d avg (30000)
    windows = {
        "30d": {"observed_days": 14, "avg": 30000.0, "sufficient": True},
        "90d": {"observed_days": 14, "low": 28000.0, "high": 35000.0, "sufficient": True}
    }
    other_stores = [
        {"store_id": "croma", "state": "AVAILABLE", "match_class": "SAME", "match_confidence": 0.9, "price": 31000.0},
        {"store_id": "flipkart", "state": "AVAILABLE", "match_class": "SAME", "match_confidence": 0.9, "price": 32000.0}
    ]
    res = evaluate_decision(
        current_price=28000.0,
        current_mrp=35000.0,
        availability=Availability.IN_STOCK,
        deal_score=82.0,
        history_windows=windows,
        history_scope="store",
        mrp_findings=[],
        other_same_offers=other_stores
    )
    assert res["decision"] == "BUY_NOW"
    assert res["evidence_level"] == "strong"


def test_rule_3_buy_now_b2_limited_evidence_cross_store():
    # No price history (< 3 days), but cheapest among 2 other SAME stores, score 72, no findings
    other_stores = [
        {"store_id": "croma", "state": "AVAILABLE", "match_class": "SAME", "match_confidence": 0.9, "price": 25000.0},
        {"store_id": "flipkart", "state": "AVAILABLE", "match_class": "SAME", "match_confidence": 0.9, "price": 26000.0}
    ]
    res = evaluate_decision(
        current_price=22000.0,
        current_mrp=30000.0,
        availability=Availability.IN_STOCK,
        deal_score=72.0,
        history_windows={"30d": {"observed_days": 1, "sufficient": False}},
        history_scope="none",
        mrp_findings=[],
        other_same_offers=other_stores
    )
    assert res["decision"] == "BUY_NOW"
    # Confidence must be capped at 60
    assert res["confidence"] <= 60
    assert any("cross-store comparison only; no price history yet" in r["text"] for r in res["reasons"])


def test_confidence_calculation_and_caps():
    # < 3 observed days -> confidence must be capped at 50
    conf_low = calculate_confidence(
        observed_days_30=1,
        history_scope="none",
        other_same_stores_count=0,
        match_confidences=[1.0],
        freshness_weights=[1.0]
    )
    assert conf_low <= 50

    # 14 days + 2 stores -> high confidence bounded <= 95
    conf_high = calculate_confidence(
        observed_days_30=14,
        history_scope="store",
        other_same_stores_count=2,
        match_confidences=[1.0, 0.95, 0.9],
        freshness_weights=[1.0, 1.0, 1.0]
    )
    assert 70 <= conf_high <= 95
