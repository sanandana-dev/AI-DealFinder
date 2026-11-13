"""
tests/test_price_trap_detector.py
Unit tests verifying the 6 Price Trap Detector rules, mathematical formulations,
deal score calculation, and explainability.
"""
from datetime import datetime, timedelta, timezone
import pytest

from app.services.price_intelligence import price_intelligence_engine, PriceIntelligenceEngine


def test_exact_prompt_laptop_scenario():
    """
    Scenario: Laptop with Oct 1 (₹60k), Oct 5 (₹59k), Oct 10 (₹65k), Oct 15 (₹69k),
    Oct 20 (₹60k), Oct 25 (₹59.5k) and ₹80k MRP.
    Must classify as 'Potentially Misleading Discount', trigger PRE_SALE_PRICE_INFLATION
    and SUDDEN_MRP_INFLATION, and compute median_price == 60000.0.
    """
    obs = [
        {"observed_at": "2026-10-01T00:00:00Z", "selling_price": 60000.0, "mrp": 75000.0},
        {"observed_at": "2026-10-05T00:00:00Z", "selling_price": 59000.0, "mrp": 75000.0},
        {"observed_at": "2026-10-10T00:00:00Z", "selling_price": 65000.0, "mrp": 75000.0},
        {"observed_at": "2026-10-15T00:00:00Z", "selling_price": 69000.0, "mrp": 80000.0},
        {"observed_at": "2026-10-20T00:00:00Z", "selling_price": 60000.0, "mrp": 80000.0},
        {"observed_at": "2026-10-25T00:00:00Z", "selling_price": 59500.0, "mrp": 80000.0},
    ]

    res = price_intelligence_engine.evaluate_observations(obs)
    m = res["metrics"]
    conf = res["confidence"]

    assert res["deal_classification"] == "Potentially Misleading Discount"
    assert m["median_price"] == 60000.0
    assert m["current_selling_price"] == 59500.0
    assert m["current_mrp"] == 80000.0
    assert m["advertised_discount_pct"] == 25.62 or round(m["advertised_discount_pct"], 1) == 25.6
    assert m["true_discount_vs_median_pct"] == 0.83 or round(m["true_discount_vs_median_pct"], 1) == 0.8
    assert conf["level"] == "MEDIUM"

    codes = [tf["code"] for tf in res["trap_flags"]]
    assert "PRE_SALE_PRICE_INFLATION" in codes
    assert "SUDDEN_MRP_INFLATION" in codes


def test_genuine_deal_scenario():
    """
    Product stable at ₹40,000 for 90 days dropping to ₹31,999 (-20% real drop).
    Must classify as 'Genuine Deal' with deal_score >= 80 and zero trap flags.
    """
    now = datetime.now(timezone.utc)
    obs = []
    for days_ago in range(90, 0, -3):
        obs.append({
            "observed_at": (now - timedelta(days=days_ago)).isoformat(),
            "selling_price": 40000.0,
            "mrp": 50000.0,
        })
    obs.append({
        "observed_at": now.isoformat(),
        "selling_price": 31999.0,
        "mrp": 50000.0,
    })

    res = price_intelligence_engine.evaluate_observations(obs)
    assert res["deal_score"] >= 80
    assert res["deal_classification"] == "Genuine Deal"
    assert len(res["trap_flags"]) == 0
    assert res["confidence"]["level"] in ("HIGH", "MEDIUM")


def test_single_observation_cold_start():
    """
    Newly imported product with 1 observation.
    Must classify as 'Building History' with confidence_level == 'LOW' and deal_score is None.
    """
    obs = [{"observed_at": "2026-10-01T00:00:00Z", "selling_price": 1499.0, "mrp": 2999.0}]
    res = price_intelligence_engine.evaluate_observations(obs)

    assert res["deal_classification"] in ("Building History", "Insufficient Historical Data")
    assert res["status_text"] == "Building History"
    assert res["deal_score"] is None
    assert res["confidence"]["level"] == "LOW"
    assert res["confidence"]["observation_count"] == 1


def test_phantom_mrp_anchor_pattern():
    """
    Advertised discount >= 40% off MRP, product has never sold within 25% of MRP,
    and current price >= baseline.
    """
    now = datetime.now(timezone.utc)
    obs = []
    # 6 observations at ₹1,499 with ₹4,999 fake MRP (70% off claim, highest price ₹1,699 which is < 0.75 * 4999)
    for i in range(6, 0, -1):
        obs.append({
            "observed_at": (now - timedelta(days=i * 10)).isoformat(),
            "selling_price": 1499.0,
            "mrp": 4999.0,
        })
    obs.append({
        "observed_at": now.isoformat(),
        "selling_price": 1499.0,
        "mrp": 4999.0,
    })

    res = price_intelligence_engine.evaluate_observations(obs)
    codes = [tf["code"] for tf in res["trap_flags"]]
    assert "PHANTOM_MRP_ANCHOR" in codes
    assert res["deal_classification"] == "Potentially Misleading Discount"


def test_yo_yo_promotional_manipulation_pattern():
    """
    >= 3 rapid price swings (>10% up and down) within 60 days with high CV.
    """
    now = datetime.now(timezone.utc)
    obs = []
    prices = [1200.0, 1500.0, 1199.0, 1599.0, 1249.0, 1699.0, 1299.0]
    for idx, p in enumerate(prices):
        obs.append({
            "observed_at": (now - timedelta(days=(len(prices) - idx) * 7)).isoformat(),
            "selling_price": p,
            "mrp": 2499.0,
        })

    res = price_intelligence_engine.evaluate_observations(obs)
    codes = [tf["code"] for tf in res["trap_flags"]]
    assert "YO_YO_PROMOTIONAL_MANIPULATION" in codes


def test_net_effective_price_illusion_shipping_hike():
    """
    Headline selling price dropped by ₹500, but shipping charge increased by ₹400.
    """
    now = datetime.now(timezone.utc)
    obs = [
        {"observed_at": (now - timedelta(days=10)).isoformat(), "selling_price": 2000.0, "shipping_charge": 50.0, "mrp": 2500.0},
        {"observed_at": (now - timedelta(days=5)).isoformat(), "selling_price": 2000.0, "shipping_charge": 50.0, "mrp": 2500.0},
        {"observed_at": now.isoformat(), "selling_price": 1500.0, "shipping_charge": 450.0, "mrp": 2500.0},
    ]

    res = price_intelligence_engine.evaluate_observations(obs)
    codes = [tf["code"] for tf in res["trap_flags"]]
    assert "NET_EFFECTIVE_PRICE_ILLUSION" in codes


def test_category_peer_overpricing_cross_marketplace():
    """
    Current listing price is ₹45,000, but another marketplace offers the exact same item for ₹39,000 (-13.3%).
    """
    now = datetime.now(timezone.utc)
    obs = [
        {"observed_at": (now - timedelta(days=10)).isoformat(), "selling_price": 45000.0, "mrp": 55000.0},
        {"observed_at": (now - timedelta(days=5)).isoformat(), "selling_price": 45000.0, "mrp": 55000.0},
        {"observed_at": now.isoformat(), "selling_price": 45000.0, "mrp": 55000.0},
    ]
    cross_prices = [39000.0]

    res = price_intelligence_engine.evaluate_observations(obs, cross_marketplace_prices=cross_prices)
    codes = [tf["code"] for tf in res["trap_flags"]]
    assert "CATEGORY_PEER_OVERPRICING" in codes



def test_all_time_high_deal_illusion_pattern():
    """
    Advertised discount >= 15% off MRP, but selling price is within 5% of all-time high
    and >= 5% above historical median.
    """
    now = datetime.now(timezone.utc)
    obs = [
        {"observed_at": (now - timedelta(days=50)).isoformat(), "selling_price": 9500.0, "mrp": 15000.0},
        {"observed_at": (now - timedelta(days=40)).isoformat(), "selling_price": 9800.0, "mrp": 15000.0},
        {"observed_at": (now - timedelta(days=30)).isoformat(), "selling_price": 10000.0, "mrp": 15000.0},
        {"observed_at": (now - timedelta(days=20)).isoformat(), "selling_price": 10200.0, "mrp": 15000.0},
        {"observed_at": (now - timedelta(days=10)).isoformat(), "selling_price": 12200.0, "mrp": 15000.0},
        {"observed_at": now.isoformat(), "selling_price": 12000.0, "mrp": 15000.0},
    ]

    res = price_intelligence_engine.evaluate_observations(obs)
    codes = [tf["code"] for tf in res["trap_flags"]]
    assert "ALL_TIME_HIGH_DEAL_ILLUSION" in codes
    assert res["buyer_guidance"]["recommendation"] == "DONT_BUY_TRAP"
    assert res["buyer_guidance"]["is_overpaying"] is True
    assert res["buyer_guidance"]["overpaying_rupees"] > 0
    assert "buyer_action" in res["trap_flags"][0]
    assert "financial_impact" in res["trap_flags"][0]


def test_stealth_price_creep_pattern():
    """
    Price has steadily crawled upwards by >= 8% over 30-60 days while discount banner stays active.
    """
    now = datetime.now(timezone.utc)
    obs = [
        {"observed_at": (now - timedelta(days=55)).isoformat(), "selling_price": 2000.0, "mrp": 3500.0},
        {"observed_at": (now - timedelta(days=45)).isoformat(), "selling_price": 2050.0, "mrp": 3500.0},
        {"observed_at": (now - timedelta(days=35)).isoformat(), "selling_price": 2150.0, "mrp": 3500.0},
        {"observed_at": (now - timedelta(days=25)).isoformat(), "selling_price": 2200.0, "mrp": 3500.0},
        {"observed_at": (now - timedelta(days=15)).isoformat(), "selling_price": 2280.0, "mrp": 3500.0},
        {"observed_at": now.isoformat(), "selling_price": 2350.0, "mrp": 3500.0},
    ]

    res = price_intelligence_engine.evaluate_observations(obs)
    codes = [tf["code"] for tf in res["trap_flags"]]
    assert "STEALTH_PRICE_CREEP" in codes
    tf = next(t for t in res["trap_flags"] if t["code"] == "STEALTH_PRICE_CREEP")
    assert "buyer_action" in tf
    assert "financial_impact" in tf


def test_artificial_urgency_trap_pattern():
    """
    Flash deal / urgency banner, but item has been at or below this price for >= 60% of observed days.
    """
    now = datetime.now(timezone.utc)
    obs = []
    # 7 of 10 observations at 999
    for i in range(10, 0, -1):
        sp = 999.0 if i not in (3, 4, 5) else 1299.0
        obs.append({
            "observed_at": (now - timedelta(days=i * 5)).isoformat(),
            "selling_price": sp,
            "mrp": 1999.0,
        })
    obs.append({
        "observed_at": now.isoformat(),
        "selling_price": 999.0,
        "mrp": 1999.0,
    })

    res = price_intelligence_engine.evaluate_observations(obs)
    codes = [tf["code"] for tf in res["trap_flags"]]
    assert "ARTIFICIAL_URGENCY_TRAP" in codes


def test_pro_buyer_guidance_and_actionable_savings():
    """
    Asserts buyer guidance object contains target buy price, action steps,
    fair price range, risk level, and overpaying statistics.
    """
    now = datetime.now(timezone.utc)
    obs = [
        {"observed_at": (now - timedelta(days=60)).isoformat(), "selling_price": 4000.0, "mrp": 6000.0},
        {"observed_at": (now - timedelta(days=40)).isoformat(), "selling_price": 3800.0, "mrp": 6000.0},
        {"observed_at": (now - timedelta(days=20)).isoformat(), "selling_price": 3900.0, "mrp": 6000.0},
        {"observed_at": now.isoformat(), "selling_price": 3200.0, "mrp": 6000.0},
    ]

    res = price_intelligence_engine.evaluate_observations(obs)
    bg = res["buyer_guidance"]
    assert "recommendation" in bg
    assert "badge_text" in bg
    assert "target_buy_price" in bg
    assert "real_savings_rupees" in bg
    assert "advertised_savings_rupees" in bg
    assert "risk_level" in bg
    assert "risk_score" in bg
    assert len(bg["action_steps"]) > 0
    assert "fair_price_range" in bg
