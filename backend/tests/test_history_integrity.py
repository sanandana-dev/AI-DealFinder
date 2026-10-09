from datetime import datetime, timedelta, timezone
import pytest
from app import db
from app.config import settings
from app.models import PricePoint
from app.pricing import compute_history_stats, predict_price_direction


def test_record_price_observation_deduplication(tmp_path, monkeypatch):
    """
    S1.4: Deduplicate to at most one observation per (variant, store, day) via UPSERT keeping the latest.
    10 scans in one day yield 1 row per store.
    """
    test_db = str(tmp_path / "test_dedup.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()

    v_key = "apple|iphone 15|128gb|none|black|none|none|none|none|smartphone|none|none"
    store = "amazon_in"
    day1_base = datetime(2026, 10, 1, 8, 0, 0, tzinfo=timezone.utc)

    # 10 scans in one day with varying prices -> UPSERT keeps latest price, yields exactly 1 row
    for i in range(10):
        t = day1_base + timedelta(hours=i)
        price = 70000.0 - (i * 100.0)
        db.record_price_observation(v_key, store, price, 79999.0, t)

    history_day1 = db.get_history(v_key)
    assert len(history_day1) == 1, "10 scans on same day must yield exactly 1 row per store"
    assert history_day1[0]["price"] == 69100.0, "UPSERT must keep latest observation of the day"

    # Scan on a new calendar day -> yields a 2nd row
    day2 = day1_base + timedelta(days=1)
    db.record_price_observation(v_key, store, 68500.0, 79999.0, day2)
    history_day2 = db.get_history(v_key)
    assert len(history_day2) == 2, "Scans on distinct days must yield distinct rows"


def test_compute_history_stats_requires_7_distinct_days():
    """
    S1.5: 6 observations on 1 day gives sufficient=False and no verdict above INSUFFICIENT_DATA;
    8 distinct days yields stats.
    """
    base = datetime(2026, 9, 1, 12, 0, 0, tzinfo=timezone.utc)

    # 6 observations on one single day -> insufficient data (only 1 distinct day)
    points_same_day = [
        PricePoint(price=50000.0 - i * 100, mrp=60000.0, observed_at=base + timedelta(hours=i), store_id="amazon_in")
        for i in range(6)
    ]
    stats_same_day = compute_history_stats(points_same_day)
    assert stats_same_day.sufficient is False
    assert stats_same_day.trend == "insufficient_data"
    assert stats_same_day.avg_30d is None

    # 6 distinct days -> insufficient data (settings default is 7 distinct days)
    points_6days = [
        PricePoint(price=50000.0, mrp=60000.0, observed_at=base + timedelta(days=i), store_id="amazon_in")
        for i in range(6)
    ]
    stats_6 = compute_history_stats(points_6days)
    assert stats_6.sufficient is False
    assert stats_6.trend == "insufficient_data"
    assert stats_6.avg_30d is None

    # 8 distinct days -> sufficient data
    points_8days = [
        PricePoint(price=50000.0, mrp=60000.0, observed_at=base + timedelta(days=i), store_id="amazon_in")
        for i in range(8)
    ]
    stats_8 = compute_history_stats(points_8days)
    assert stats_8.sufficient is True
    assert stats_8.avg_30d is not None
    assert stats_8.days_of_data >= 7


def test_predict_price_direction_time_based_weekly_slope():
    base = datetime(2026, 9, 1, 12, 0, 0, tzinfo=timezone.utc)

    # 4 days -> insufficient_data
    points_short = [
        PricePoint(price=50000.0, observed_at=base + timedelta(days=i), store_id="amazon_in")
        for i in range(4)
    ]
    pred_short = predict_price_direction(points_short, current_price=50000.0)
    assert pred_short.direction == "insufficient_data"

    # 7 distinct days with falling trend (dropping 1000 per day from 50000, which is > 1.5% per week)
    points_falling = [
        PricePoint(price=50000.0 - (i * 1000.0), observed_at=base + timedelta(days=i), store_id="amazon_in")
        for i in range(7)
    ]
    pred_falling = predict_price_direction(points_falling, current_price=44000.0)
    assert pred_falling.trend == "falling"
    assert pred_falling.direction == "wait"
    assert pred_falling.direction != "avoid"  # avoid may only be returned via explicit rule

    # 7 distinct days with rising trend (increasing 1000 per day from 50000, which is > 1.5% per week)
    points_rising = [
        PricePoint(price=50000.0 + (i * 1000.0), observed_at=base + timedelta(days=i), store_id="amazon_in")
        for i in range(7)
    ]
    pred_rising = predict_price_direction(points_rising, current_price=56000.0)
    assert pred_rising.trend == "rising"
    assert pred_rising.direction == "buy_now"
    assert pred_rising.direction != "avoid"
