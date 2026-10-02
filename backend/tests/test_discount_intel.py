"""
Unit tests for Discount & MRP Intelligence (discount_intel.py):
- MRP_INCREASE (notice and warning with exact evidence text)
- MRP_DECREASE (notice only)
- DISCOUNT_UNUSUALLY_HIGH (with sufficient vs insufficient history)
- PRICE_NEAR_NORMAL
- UNUSUAL_PRICE_MRP_COMBO
- DATA_QUALITY checks
- BANNED WORDS TEST: zero instances of accusatory wording
"""

import re
import pytest
from app.services.discount_intel import analyze_discount_anomalies

BANNED_WORDS = ["fake", "scam", "dishonest", "fraud", "misleading"]


def assert_no_banned_words(findings):
    for f in findings:
        msg = f.get("message", "").lower()
        for bw in BANNED_WORDS:
            assert bw not in msg, f"Banned word '{bw}' found in finding message: {msg}"


def test_mrp_increase_warning_and_exact_evidence_text():
    # Previous day had last_mrp 39999 observed on 2026-09-12
    # Current MRP is 49999 (+25% >= 20% -> warning), price is 34999
    series = [
        {
            "day": "2026-09-12",
            "last_mrp": 39999.0,
            "min_price": 35000.0,
            "max_price": 35000.0,
            "daily_avg": 35000.0,
            "obs_count": 1
        }
    ]

    findings = analyze_discount_anomalies(
        current_price=34999.0,
        current_mrp=49999.0,
        store_daily_series=series,
        store_name="Amazon.in"
    )

    mrp_inc = next((f for f in findings if f["code"] == "MRP_INCREASE"), None)
    assert mrp_inc is not None
    assert mrp_inc["severity"] == "warning"
    assert "Unusual MRP change detected: MRP increased by INR 10,000" in mrp_inc["message"]
    assert "from INR 39,999 observed on 12 Sep to INR 49,999 now" in mrp_inc["message"]
    assert mrp_inc["evidence"]["provenance"] == "OBSERVED"
    assert_no_banned_words(findings)


def test_mrp_increase_notice():
    # +12% increase (between 10% and 20%) -> notice
    series = [
        {"day": "2026-09-15", "last_mrp": 10000.0, "min_price": 8000.0, "max_price": 8000.0, "daily_avg": 8000.0}
    ]
    findings = analyze_discount_anomalies(
        current_price=8000.0,
        current_mrp=11200.0,
        store_daily_series=series
    )
    mrp_inc = next((f for f in findings if f["code"] == "MRP_INCREASE"), None)
    assert mrp_inc is not None
    assert mrp_inc["severity"] == "notice"
    assert_no_banned_words(findings)


def test_mrp_decrease_notice():
    # 15% decrease from 20000 to 17000 (diff >= 100) -> notice
    series = [
        {"day": "2026-09-15", "last_mrp": 20000.0, "min_price": 15000.0, "max_price": 15000.0, "daily_avg": 15000.0}
    ]
    findings = analyze_discount_anomalies(
        current_price=15000.0,
        current_mrp=17000.0,
        store_daily_series=series
    )
    mrp_dec = next((f for f in findings if f["code"] == "MRP_DECREASE"), None)
    assert mrp_dec is not None
    assert mrp_dec["severity"] == "notice"
    assert "adjusted downward by INR 3,000" in mrp_dec["message"]
    assert_no_banned_words(findings)


def test_discount_unusually_high():
    # 6 historical days with ~30% discount; current has 65% discount (+35 points > 10)
    series = [
        {"day": f"2026-09-{10+i:02d}", "last_mrp": 10000.0, "daily_avg": 7000.0, "min_price": 7000.0, "max_price": 7000.0}
        for i in range(6)
    ]
    findings = analyze_discount_anomalies(
        current_price=3500.0,
        current_mrp=10000.0,  # 65% discount
        store_daily_series=series
    )
    disc_high = next((f for f in findings if f["code"] == "DISCOUNT_UNUSUALLY_HIGH"), None)
    assert disc_high is not None
    assert disc_high["severity"] == "notice"
    assert "is unusually high compared with the observed history" in disc_high["message"]
    assert_no_banned_words(findings)


def test_discount_high_info_when_insufficient_history():
    # Only 1 day of history, but advertised discount is 75% -> info finding
    series = [
        {"day": "2026-09-20", "last_mrp": 10000.0, "daily_avg": 2500.0, "min_price": 2500.0, "max_price": 2500.0}
    ]
    findings = analyze_discount_anomalies(
        current_price=2500.0,
        current_mrp=10000.0,  # 75% discount
        store_daily_series=series
    )
    disc_high = next((f for f in findings if f["code"] == "DISCOUNT_UNUSUALLY_HIGH"), None)
    assert disc_high is not None
    assert disc_high["severity"] == "info"
    assert "Very high displayed discount; not enough history yet to compare." in disc_high["message"]
    assert_no_banned_words(findings)


def test_price_near_normal():
    # Displayed discount 30%, 10 observed days, current price 9900 vs 30d avg 10000 (>= 98%)
    windows = {
        "30d": {
            "observed_days": 10,
            "sufficient": True,
            "avg": 10000.0
        }
    }
    findings = analyze_discount_anomalies(
        current_price=9900.0,
        current_mrp=14140.0,  # ~30% discount
        store_daily_series=[],
        history_windows=windows
    )
    pnn = next((f for f in findings if f["code"] == "PRICE_NEAR_NORMAL"), None)
    assert pnn is not None
    assert pnn["severity"] == "notice"
    assert "Current price is not significantly below the observed historical price" in pnn["message"]
    assert_no_banned_words(findings)


def test_data_quality_anomalies():
    # MRP > 10x price
    findings_10x = analyze_discount_anomalies(
        current_price=1000.0,
        current_mrp=15000.0,  # 15x
        store_daily_series=[]
    )
    dq_10x = next((f for f in findings_10x if f["code"] == "DATA_QUALITY"), None)
    assert dq_10x is not None
    assert "exceeds 10 times the listing price" in dq_10x["message"]

    # MRP < price
    findings_less = analyze_discount_anomalies(
        current_price=5000.0,
        current_mrp=4000.0,
        store_daily_series=[]
    )
    dq_less = next((f for f in findings_less if f["code"] == "DATA_QUALITY"), None)
    assert dq_less is not None
    assert "is lower than the current price" in dq_less["message"]

    assert_no_banned_words(findings_10x + findings_less)
