"""
Unit tests for Price Intelligence (price_intel.py):
- Day aggregation: multiple observations in one day count as 1 observed day
- Store isolation: stores never mix in history
- 7/30/90/180 windows: sufficient (>=3 observed days) vs insufficient (<3)
- Empirical trend detection (rising, falling, flat)
- Scope fallback (store vs variant_market vs none)
"""

import uuid
from datetime import datetime, timedelta, timezone
import pytest
from app import db
from app.services.price_intel import compute_price_intel, compute_linear_slope


def test_repeated_observations_same_day_count_as_one_observed_day():
    variant_key = f"test_device_1_{uuid.uuid4().hex[:8]}"
    store_id = "amazon_in"
    today = datetime.now(timezone.utc)

    # Record 5 observations on the same day
    for p in [10000, 10200, 9900, 10100, 10000]:
        db.record_price_observation(
            variant_key=variant_key,
            store_id=store_id,
            price=p,
            mrp=12000,
            observed_at=today.isoformat()
        )

    # Compute price intel
    intel = compute_price_intel(variant_key, store_id=store_id, current_price=10000)
    w30 = intel["windows"]["30d"]

    # Even though there are 5 observations, observed_days must be 1
    assert w30["observed_days"] == 1
    # 1 observed day is < 3, so sufficient must be False
    assert w30["sufficient"] is False
    assert w30["avg"] is None
    assert w30["message"] == "Not enough historical data yet."


def test_stores_never_mixed_in_history():
    variant_key = f"test_device_2_{uuid.uuid4().hex[:8]}"
    today = datetime.now(timezone.utc)

    # 4 days of history for amazon_in
    for i in range(4):
        obs_time = (today - timedelta(days=i)).isoformat()
        db.record_price_observation(
            variant_key=variant_key,
            store_id="amazon_in",
            price=20000,
            mrp=25000,
            observed_at=obs_time
        )

    # 1 day for flipkart
    db.record_price_observation(
        variant_key=variant_key,
        store_id="flipkart",
        price=18000,
        mrp=25000,
        observed_at=today.isoformat()
    )

    # Intel for amazon_in must only reflect amazon_in (observed_days=4, avg=20000)
    intel_amz = compute_price_intel(variant_key, store_id="amazon_in", current_price=20000)
    assert intel_amz["scope"] == "store"
    assert intel_amz["windows"]["30d"]["observed_days"] == 4
    assert intel_amz["windows"]["30d"]["sufficient"] is True
    assert intel_amz["windows"]["30d"]["avg"] == 20000.0

    # Intel for flipkart has only 1 day, so fallback scope is variant_market (has >= 3 distinct days)
    intel_fk = compute_price_intel(variant_key, store_id="flipkart", current_price=18000)
    assert intel_fk["scope"] == "variant_market"


def test_sufficient_history_statistics_and_trend():
    variant_key = f"test_device_trend_{uuid.uuid4().hex[:8]}"
    store_id = "amazon_in"
    today = datetime.now(timezone.utc)

    # 10 days of falling prices: 10000, 9900, 9800, ..., 9100
    for i in range(10):
        obs_time = (today - timedelta(days=9 - i)).isoformat()
        db.record_price_observation(
            variant_key=variant_key,
            store_id=store_id,
            price=10000 - (i * 100),
            mrp=12000,
            observed_at=obs_time
        )

    intel = compute_price_intel(variant_key, store_id=store_id, current_price=9100)
    w30 = intel["windows"]["30d"]

    assert w30["observed_days"] == 10
    assert w30["sufficient"] is True
    assert w30["low"] == 9100.0
    assert w30["high"] == 10000.0
    assert w30["trend"] == "falling"


def test_linear_slope_computation():
    # Strict downward slope (requires >= 7 points)
    pts_falling = [(i, 100.0 - (i * 2.0)) for i in range(8)]
    slope_falling = compute_linear_slope(pts_falling)
    assert slope_falling is not None
    assert slope_falling < 0

    # Strict upward slope
    pts_rising = [(i, 100.0 + (i * 2.0)) for i in range(8)]
    slope_rising = compute_linear_slope(pts_rising)
    assert slope_rising is not None
    assert slope_rising > 0

    # Flat
    pts_flat = [(i, 100.0) for i in range(8)]
    slope_flat = compute_linear_slope(pts_flat)
    assert slope_flat == 0.0

    # Under 7 points returns None
    assert compute_linear_slope([(0, 100.0), (1, 90.0)]) is None
