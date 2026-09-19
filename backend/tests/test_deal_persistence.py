import pytest

from app import db
from app.services.broadcast import is_meaningful_price_change


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    yield


def test_is_meaningful_price_change():
    assert is_meaningful_price_change(100.0, 97.0, threshold_pct=3.0) is True  # 3% drop
    assert is_meaningful_price_change(100.0, 98.0, threshold_pct=3.0) is False # 2% drop
    assert is_meaningful_price_change(100.0, 94.0, threshold_pct=3.0) is True  # 6% drop
    assert is_meaningful_price_change(0.0, 50.0, threshold_pct=3.0) is True    # from zero


def test_upsert_deal_new_and_repeat_scan():
    # 1. Insert new deal
    deal_id, is_new_or_drop = db.upsert_deal(
        variant_key="apple|iphone 16|128gb|none|black|none",
        product_title="Apple iPhone 16 (128 GB) - Black",
        brand="Apple",
        store_id="amazon_in",
        store_name="Amazon.in",
        url="https://www.amazon.in/dp/B0BDK62PDX",
        current_price=79900.0,
        mrp=79900.0,
        displayed_discount_pct=0.0,
        verified_discount_pct=None,
        deal_score=75.0,
        confidence=0.9,
        discount_tier=None,
        availability="in_stock",
        is_suspicious_discount=False,
        source="amazon_in",
    )
    assert deal_id > 0
    assert is_new_or_drop is True

    # Mark as sent to Telegram
    db.mark_deal_telegram_sent(deal_id)
    deal = db.get_deal_by_variant_and_store("apple|iphone 16|128gb|none|black|none", "amazon_in")
    assert deal["telegram_sent"] == 1
    assert deal["telegram_sent_at"] is not None

    # 2. Rescan at exact same price: should NOT re-alert
    deal_id_2, is_new_or_drop_2 = db.upsert_deal(
        variant_key="apple|iphone 16|128gb|none|black|none",
        product_title="Apple iPhone 16 (128 GB) - Black",
        brand="Apple",
        store_id="amazon_in",
        store_name="Amazon.in",
        url="https://www.amazon.in/dp/B0BDK62PDX",
        current_price=79900.0,
        mrp=79900.0,
        displayed_discount_pct=0.0,
        verified_discount_pct=None,
        deal_score=75.0,
        confidence=0.9,
        discount_tier=None,
        availability="in_stock",
        is_suspicious_discount=False,
        source="amazon_in",
    )
    assert deal_id_2 == deal_id
    assert is_new_or_drop_2 is False

    # 3. Rescan with minor price fluctuation (<3% drop, e.g. from 79900 to 79000 = ~1.1%): should NOT re-alert
    deal_id_3, is_new_or_drop_3 = db.upsert_deal(
        variant_key="apple|iphone 16|128gb|none|black|none",
        product_title="Apple iPhone 16 (128 GB) - Black",
        brand="Apple",
        store_id="amazon_in",
        store_name="Amazon.in",
        url="https://www.amazon.in/dp/B0BDK62PDX",
        current_price=79000.0,
        mrp=79900.0,
        displayed_discount_pct=1.1,
        verified_discount_pct=None,
        deal_score=76.0,
        confidence=0.9,
        discount_tier=None,
        availability="in_stock",
        is_suspicious_discount=False,
        source="amazon_in",
        re_alert_price_threshold_pct=3.0,
    )
    assert deal_id_3 == deal_id
    assert is_new_or_drop_3 is False

    # 4. Rescan with meaningful price drop (>=3% drop, e.g. from 79000 to 74000 = ~6.3%): MUST re-alert!
    deal_id_4, is_new_or_drop_4 = db.upsert_deal(
        variant_key="apple|iphone 16|128gb|none|black|none",
        product_title="Apple iPhone 16 (128 GB) - Black",
        brand="Apple",
        store_id="amazon_in",
        store_name="Amazon.in",
        url="https://www.amazon.in/dp/B0BDK62PDX",
        current_price=74000.0,
        mrp=79900.0,
        displayed_discount_pct=7.4,
        verified_discount_pct=None,
        deal_score=85.0,
        confidence=0.9,
        discount_tier="65-69",
        availability="in_stock",
        is_suspicious_discount=False,
        source="amazon_in",
        re_alert_price_threshold_pct=3.0,
    )
    assert deal_id_4 == deal_id
    assert is_new_or_drop_4 is True

    # Check updated deal state
    updated_deal = db.get_deal_by_variant_and_store("apple|iphone 16|128gb|none|black|none", "amazon_in")
    assert updated_deal["current_price"] == 74000.0
    assert updated_deal["telegram_sent"] == 0  # flipped back to 0 so it can be delivered!
