import pytest
from datetime import datetime, timedelta, timezone
from app import db


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_track_cd.db")
    db.init_db()
    yield


def test_tracked_product_alert_lifecycle():
    """Verify target price reach, alert recording, and cooldown deduplication."""
    user_id = "user_test_1"
    variant = "apple|iphone-15|128gb|none|black|none|none|none|none"

    # User tracks product at target price 70,000
    db.add_tracked_product(user_id=user_id, variant_key=variant, target_price=70000.0)
    tracked = db.get_tracked_products_by_user(user_id)
    assert len(tracked) == 1
    assert tracked[0]["target_price"] == 70000.0
    assert tracked[0]["last_alerted_price"] is None

    # First alert at ₹69,999
    db.enqueue_notification(user_id, variant, "iPhone dropped to ₹69,999")
    db.update_tracked_alert(user_id, variant, 69999.0)

    updated = db.get_tracked_products_by_user(user_id)[0]
    assert updated["last_alerted_price"] == 69999.0
    assert updated["last_alerted_at"] is not None

    # Check pending notifications
    pending = db.get_pending_notifications(user_id)
    assert len(pending) == 1
    db.mark_notification_sent(pending[0]["id"])

    # Unsent pending should now be 0
    assert len(db.get_pending_notifications(user_id)) == 0


def test_deal_radar_event_cooldown_deduplication():
    """Verify Deal Radar deduplicates identical events within cooldown window."""
    variant = "sony|wh-1000xm5|none|none|black|none|none|none|none"

    # First event recorded
    id1 = db.record_deal_event(
        variant_key=variant,
        event_type="new_90d_low",
        magnitude=2000.0,
        detail="New 90-day low: ₹24,990",
        cooldown_hours=6.0,
    )
    assert id1 is not None

    # Duplicate event 10 minutes later should be suppressed
    id2 = db.record_deal_event(
        variant_key=variant,
        event_type="new_90d_low",
        magnitude=2000.0,
        detail="New 90-day low: ₹24,990",
        cooldown_hours=6.0,
    )
    assert id2 is None

    # Different event type should still be recorded
    id3 = db.record_deal_event(
        variant_key=variant,
        event_type="major_drop",
        magnitude=15.0,
        detail="Major drop 15%",
        cooldown_hours=6.0,
    )
    assert id3 is not None
