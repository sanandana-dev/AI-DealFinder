import pytest

from app.models import HistoryStats
from app.scoring import compute_discount_pct, compute_verified_discount, discount_tier


def test_discount_tier_boundaries():
    assert discount_tier(None) is None
    assert discount_tier(50.0) is None
    assert discount_tier(64.9) is None
    assert discount_tier(65.0) == "65-69"
    assert discount_tier(69.9) == "65-69"
    assert discount_tier(70.0) == "70-79"
    assert discount_tier(79.9) == "70-79"
    assert discount_tier(80.0) == "80-89"
    assert discount_tier(89.9) == "80-89"
    assert discount_tier(90.0) == "90-94"
    assert discount_tier(94.9) == "90-94"
    assert discount_tier(95.0) == "95-98"
    assert discount_tier(98.9) == "95-98"
    assert discount_tier(99.0) == "99+"
    assert discount_tier(99.9) == "99+"
    assert discount_tier(100.0) == "99+"


def test_compute_discount_pct():
    assert compute_discount_pct(100.0, 80.0) == 20.0
    assert compute_discount_pct(100.0, 100.0) == 0.0
    assert compute_discount_pct(0.0, 50.0) == 0.0
    assert compute_discount_pct(1000.0, 200.0) == 80.0


def test_compute_verified_discount_no_history():
    history = HistoryStats(days_of_data=0)
    pct, basis = compute_verified_discount(5000.0, history)
    assert pct is None
    assert "insufficient price history" in basis


def test_compute_verified_discount_beats_90d_low():
    history = HistoryStats(days_of_data=90, low_90d=10000.0, avg_30d=12000.0)
    pct, basis = compute_verified_discount(7000.0, history)
    # 7000 is 30% below 10000 low_90d
    assert pct == 30.0
    assert "90-day low" in basis


def test_compute_verified_discount_vs_30d_average():
    history = HistoryStats(days_of_data=60, low_90d=4000.0, avg_30d=10000.0)
    # 5000 is above low_90d (4000), but 50% below avg_30d (10000)
    pct, basis = compute_verified_discount(5000.0, history)
    assert pct == 50.0
    assert "30-day average" in basis


def test_compute_verified_discount_above_average():
    history = HistoryStats(days_of_data=60, low_90d=8000.0, avg_30d=10000.0)
    # 11000 is above avg_30d
    pct, basis = compute_verified_discount(11000.0, history)
    assert pct == 0.0
    assert "above 30-day average" in basis
