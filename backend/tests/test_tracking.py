"""
Tests for Phase 3.2: User Product Tracking & Notification Enqueueing.
"""
from datetime import datetime, timezone
import os
import sys
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.main import app
from app import db as db_module
from app.models import (
    NormalizedOffer, NormalizedSpecs, ScoredOffer, Availability,
    ExtractionMethod, VariantResult, HistoryStats, FakeDiscountFlag,
    ConfidenceBreakdown, DealVerdict
)
from app.services.scheduler import deal_scan_job


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test_tracking.db")
    db_module.init_db()
    yield


client = TestClient(app)


def test_tracking_crud_endpoints():
    # 1. Sign up a user and upgrade to pro for watchlist access
    user_res = client.post(
        "/api/v1/auth/signup",
        json={"email": "tracker@example.com", "password": "password123"},
    )
    assert user_res.status_code == 200
    token = user_res.json()["token"]
    user_id = user_res.json()["user_id"]
    db_module.update_user_tier(user_id, "pro")
    auth_header = {"Authorization": f"Bearer {token}"}

    # 2. Unauthorized / Free access rejected
    r_unauth = client.get("/api/v1/track/mine")
    assert r_unauth.status_code in (401, 403)

    # 3. Track a product
    track_res = client.post(
        "/api/v1/track",
        json={"variant_key": "apple|iphone 16|128gb|none|black|none", "target_price": 74999.0},
        headers=auth_header,
    )
    assert track_res.status_code == 200
    assert track_res.json()["status"] == "tracked"

    # 4. View in track/mine
    mine_res = client.get("/api/v1/track/mine", headers=auth_header)
    assert mine_res.status_code == 200
    tracked_items = mine_res.json()["tracked"]
    assert len(tracked_items) == 1
    assert tracked_items[0]["variant_key"] == "apple|iphone 16|128gb|none|black|none"
    assert tracked_items[0]["target_price"] == 74999.0

    # 5. Untrack product
    del_res = client.delete(
        "/api/v1/track/apple|iphone 16|128gb|none|black|none",
        headers=auth_header,
    )
    assert del_res.status_code == 200
    assert del_res.json()["status"] == "untracked"

    # 6. Verify empty
    mine_empty = client.get("/api/v1/track/mine", headers=auth_header)
    assert len(mine_empty.json()["tracked"]) == 0


@pytest.mark.asyncio
async def test_scheduler_enqueues_notification_on_price_drop(monkeypatch):
    # Setup user and tracked product
    user = db_module.create_user("user_123", "alert@example.com", "hash")
    v_key = "apple|iphone 16|128gb|none|black|none"
    db_module.add_tracked_product(user_id="user_123", variant_key=v_key, target_price=75000.0)

    now = datetime.now(timezone.utc)
    specs = NormalizedSpecs(brand="Apple", model="iPhone 16", storage="128GB")
    hist = HistoryStats(days_of_data=30, avg_30d=79000.0, low_90d=76000.0)
    fake_flag = FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=0.0, real_discount_vs_30d_pct=None)
    conf = ConfidenceBreakdown(freshness_weight=1.0, extraction_weight=1.0, match_weight=1.0, source_status_weight=1.0, overall=0.9)

    # Current price dropped to ₹72,000 (below target ₹75,000)
    offer = NormalizedOffer(
        offer_id="off_drop_1",
        store_id="amazon_in",
        store_name="Amazon.in",
        source_title="Apple iPhone 16 (128 GB)",
        url="https://www.amazon.in/dp/B0TEST",
        price=72000.0,
        final_price=72000.0,
        availability=Availability.IN_STOCK,
        specs=specs,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=now,
    )
    scored = ScoredOffer(
        offer=offer,
        history=hist,
        fake_discount=fake_flag,
        confidence=conf,
        deal_score=92.0,
        verdict=DealVerdict.BUY,
        explanation="Massive drop",
    )
    variant = VariantResult(
        variant_key=v_key,
        canonical_title="Apple iPhone 16 128GB",
        specs=specs,
        best_offer=scored,
        all_offers=[scored],
        total_offers=1,
        sources_checked=1,
    )

    async def mock_gather():
        return [variant], 1, 1, 0, 0

    monkeypatch.setattr("app.services.scheduler._gather_candidate_deals", mock_gather)

    # Run scan job
    await deal_scan_job()

    # Assert pending notification was enqueued
    notifications = db_module.get_pending_notifications(user_id="user_123")
    assert len(notifications) == 1
    notif = notifications[0]
    assert notif["variant_key"] == v_key
    assert "₹72,000" in notif["message"]
    assert notif["sent"] == 0
