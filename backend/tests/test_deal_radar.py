"""
Tests for Phase 3.3: Statistical Deal Radar (backend/app/services/deal_radar.py).
"""
import os
import sys
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.main import app
from app import db as db_module
from app.models import HistoryStats
from app.services.deal_radar import detect_events


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test_radar.db")
    db_module.init_db()
    yield


client = TestClient(app)


def test_deal_radar_negative_test_normal_noise_does_not_fire():
    """Ordinary daily fluctuation should NEVER trigger a Deal Radar event."""
    hist = HistoryStats(
        days_of_data=60,
        avg_90d=50000.0,
        std_90d=2000.0,
        low_90d=46000.0,
        high_90d=54000.0,
        median_90d=50000.0,
    )
    # Price is 49,000 (0.5 sigma drop, well within normal noise)
    event = detect_events(
        variant_key="test|laptop|none|none|gray|none",
        current_price=49000.0,
        history=hist,
        store_prices={"store_a": 49000.0, "store_b": 50500.0},
        previous_store_prices={"store_a": 49500.0, "store_b": 50000.0},
    )
    assert event is None


def test_deal_radar_fires_on_two_sigma_drop():
    """engineered >= 2 standard deviations drop triggers stddev_drop event."""
    hist = HistoryStats(
        days_of_data=60,
        avg_90d=50000.0,
        std_90d=2000.0,
        low_90d=44000.0,
        high_90d=54000.0,
        median_90d=50000.0,
    )
    # Price is 45,500 (drop of 4,500 >= 2.25 sigma)
    event = detect_events(
        variant_key="test|laptop|none|none|gray|none",
        current_price=45500.0,
        history=hist,
    )
    assert event is not None
    assert event.event_type == "stddev_drop"
    assert event.magnitude >= 2.0
    assert "2.2σ below the 90-day mean" in event.detail or "2.3σ" in event.detail


def test_deal_radar_fires_on_new_90d_low():
    """Price lower than 90-day historical low triggers new_90d_low event."""
    hist = HistoryStats(
        days_of_data=60,
        avg_90d=50000.0,
        std_90d=3000.0,
        low_90d=47000.0,
        high_90d=52000.0,
        median_90d=50000.0,
    )
    # Price is 46,000 (new 90d low, drops by 1000)
    event = detect_events(
        variant_key="test|tv|none|none|black|none",
        current_price=46000.0,
        history=hist,
    )
    assert event is not None
    assert event.event_type == "new_90d_low"
    assert event.magnitude == 1000.0
    assert "beats prior 90-day low" in event.detail


def test_deal_radar_fires_on_multi_store_drop():
    """Simultaneous drop across >= 2 stores in the same cycle."""
    hist = HistoryStats(days_of_data=30, avg_90d=30000.0, low_90d=25000.0)
    store_prices = {"amazon_in": 27000.0, "flipkart": 27200.0}
    prev_prices = {"amazon_in": 29000.0, "flipkart": 29500.0}

    event = detect_events(
        variant_key="test|phone|none|none|blue|none",
        current_price=27000.0,
        history=hist,
        store_prices=store_prices,
        previous_store_prices=prev_prices,
    )
    assert event is not None
    assert event.event_type == "multi_store_drop"
    assert event.magnitude == 2.0
    assert "2 stores" in event.detail


def test_deal_radar_api_endpoint():
    db_module.record_deal_event(
        variant_key="test|gadget|128gb",
        event_type="stddev_drop",
        magnitude=2.5,
        detail="Price is 2.5σ below 90-day mean",
    )
    resp = client.get("/api/v1/deal-radar")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 1
    assert data["events"][0]["event_type"] == "stddev_drop"
    assert data["events"][0]["magnitude"] == 2.5
