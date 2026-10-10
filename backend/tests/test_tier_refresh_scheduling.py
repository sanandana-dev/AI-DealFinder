"""
Regression tests for Tier-Based Product Price Refresh Scheduling.

Verifies:
1. FREE = 24 hours, PRO = 8 hours, ULTRA = 3 hours (configurable).
2. Backend enforcement against client-side plan spoofing.
3. Shared observations for users tracking the same product (no duplicate retailer requests).
4. Deduplication of concurrent refresh requests.
5. Failed refreshes preserve prior verified prices and observation timestamps.
6. Correct scheduling after plan upgrades, downgrades, and restarts.
7. No fabricated successful refreshes when sources fail (timeouts, 429s, 0 price).
"""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import db
from app.plans import (
    PLAN_FREE,
    PLAN_PRO,
    PLAN_ULTRA,
    TIER_REFRESH_INTERVALS_HOURS,
    get_tier_refresh_interval_hours,
)


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_tier_refresh.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()


def test_tier_refresh_intervals_mapping():
    """Requirement: FREE = 24h, PRO = 8h, ULTRA = 3h."""
    assert get_tier_refresh_interval_hours(PLAN_FREE) == 24.0
    assert get_tier_refresh_interval_hours(PLAN_PRO) == 8.0
    assert get_tier_refresh_interval_hours(PLAN_ULTRA) == 3.0
    assert get_tier_refresh_interval_hours("unknown_tier") == 24.0


def test_backend_enforcement_against_plan_spoofing():
    """Requirement: Never trust a plan or interval supplied by frontend."""
    client = TestClient(app)

    # 1. Sign up a genuine free user
    res = client.post("/api/v1/auth/signup", json={"email": "freeuser@example.com", "password": "password123"})
    assert res.status_code == 200
    token = res.json()["token"]
    user_id = res.json()["user_id"]
    headers = {"Authorization": f"Bearer {token}"}

    # Verify user tier in DB is free
    user_row = db.get_user_by_id(user_id)
    assert user_row["tier"] == "free"

    # Attempt to spoof plan by sending tier='ultra' or interval=1 in body
    # Even if they attempt to pass custom tier attributes, backend determines tier from DB
    v_key = "apple|iphone 16|128gb|none|black|none"
    res_track = client.post(
        "/api/v1/track",
        json={
            "variant_key": v_key,
            "target_price": 70000.0,
            "tier": "ultra",
            "interval_hours": 1,
            "plan": "ultra",
        },
        headers=headers,
    )
    # If free users are gated from watchlist or allowed, verify tier assigned to schedule is strictly 'free' (24h)
    if res_track.status_code == 403:
        # Free users require pro for watchlist feature gating, let's create a pro user to test spoofing ultra
        db.update_user_tier(user_id, "pro")
        res_track = client.post(
            "/api/v1/track",
            json={
                "variant_key": v_key,
                "target_price": 70000.0,
                "tier": "ultra",
                "interval_hours": 1,
                "plan": "ultra",
            },
            headers=headers,
        )
        assert res_track.status_code == 200
        sched = db.get_tracked_product_schedule(v_key)
        assert sched is not None
        # Must be PRO (8h), NOT ULTRA (3h) or spoofed 1h!
        assert sched["effective_tier"] == "pro"
        assert sched["refresh_interval_hours"] == 8.0
    else:
        assert res_track.status_code == 200
        sched = db.get_tracked_product_schedule(v_key)
        assert sched is not None
        assert sched["effective_tier"] == "free"
        assert sched["refresh_interval_hours"] == 24.0


def test_shared_observations_and_multi_user_tracking():
    """Requirement: Share fetched price observations between users tracking the same product.
    Do not create duplicate retailer requests for each user.
    """
    v_key = "samsung|galaxy s24|256gb|none|gray|none"

    # User 1: FREE user (target 65,000)
    db.create_user("u_free", "user1@example.com", "hash", tier="free")
    db.add_tracked_product("u_free", v_key, target_price=65000.0)

    # User 2: PRO user (target 70,000)
    db.create_user("u_pro", "user2@example.com", "hash", tier="pro")
    db.add_tracked_product("u_pro", v_key, target_price=70000.0)

    # Effective tier must be PRO (8h) because PRO user is tracking it
    sched = db.get_tracked_product_schedule(v_key)
    assert sched is not None
    assert sched["effective_tier"] == "pro"
    assert sched["refresh_interval_hours"] == 8.0

    # User 3: ULTRA user joins (target 72,000)
    db.create_user("u_ultra", "user3@example.com", "hash", tier="ultra")
    db.add_tracked_product("u_ultra", v_key, target_price=72000.0)

    # Effective tier upgrades to ULTRA (3h)
    sched2 = db.get_tracked_product_schedule(v_key)
    assert sched2["effective_tier"] == "ultra"
    assert sched2["refresh_interval_hours"] == 3.0


def test_plan_downgrade_and_upgrade_recalculation():
    """Requirement: Recalculate next refresh time when user's plan changes.
    A downgrade must not grant the previous tier's refresh frequency.
    """
    v_key = "sony|wh-1000xm5|none|none|black|none"
    db.create_user("u_sub", "subscriber@example.com", "hash", tier="ultra")
    db.add_tracked_product("u_sub", v_key, target_price=24000.0)

    # Simulate a successful observation 4 hours ago
    now = datetime.now(timezone.utc)
    four_hours_ago = (now - timedelta(hours=4)).isoformat()
    db.record_successful_refresh(
        variant_key=v_key,
        price=25000.0,
        store_id="amazon_in",
        url="https://www.amazon.in/dp/B0TEST",
        now_iso=four_hours_ago,
    )

    sched = db.get_tracked_product_schedule(v_key)
    assert sched["effective_tier"] == "ultra"
    assert sched["refresh_interval_hours"] == 3.0

    # Downgrade user to FREE
    db.update_user_tier("u_sub", "free")
    db.recalculate_all_user_schedules("u_sub")

    sched_after = db.get_tracked_product_schedule(v_key)
    assert sched_after["effective_tier"] == "free"
    assert sched_after["refresh_interval_hours"] == 24.0

    # Next eligible refresh must now be 24 hours after four_hours_ago (i.e., 20 hours in the future)
    next_dt = datetime.fromisoformat(sched_after["next_eligible_refresh_at"])
    if next_dt.tzinfo is None:
        next_dt = next_dt.replace(tzinfo=timezone.utc)
    diff_from_now = (next_dt - now).total_seconds() / 3600.0
    # Must be approximately 20 hours in the future (between 19.5 and 20.5)
    assert 19.0 <= diff_from_now <= 21.0


def test_failed_refresh_preserves_prior_verified_price():
    """Requirement: Failed requests, timeouts, blocked pages and missing prices
    must not be recorded as successful price updates, and must not erase last known valid price.
    """
    v_key = "apple|macbook air m3|16gb|512gb|space gray|none"
    db.create_user("u_mac", "mac@example.com", "hash", tier="pro")
    db.add_tracked_product("u_mac", v_key, target_price=110000.0)

    # 1. Initial valid price
    t_valid = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    db.record_successful_refresh(
        variant_key=v_key,
        price=115000.0,
        store_id="amazon_in",
        url="https://amazon.in/dp/B0MAC",
        now_iso=t_valid,
    )

    sched = db.get_tracked_product_schedule(v_key)
    assert sched["last_observed_price"] == 115000.0
    assert sched["last_successful_refresh_at"] == t_valid
    assert sched["refresh_status"] == "fresh"

    # 2. Simulate failed refresh (timeout / 429 / blocked)
    t_fail = datetime.now(timezone.utc).isoformat()
    db.record_failed_refresh(
        variant_key=v_key,
        error="HTTP 429: Retailer rate limit exceeded",
        now_iso=t_fail,
    )

    sched_fail = db.get_tracked_product_schedule(v_key)
    # The valid price and success timestamp must NOT be erased or set to None / 0!
    assert sched_fail["last_observed_price"] == 115000.0
    assert sched_fail["last_successful_refresh_at"] == t_valid
    assert sched_fail["consecutive_failures"] == 1
    assert "rate limit" in sched_fail["last_error"].lower()
    assert sched_fail["refresh_status"] in ("unavailable", "stale")


def test_no_fabricated_successful_refreshes_on_zero_or_missing_price():
    """Requirement: Do not invent prices or timestamps. 0 price or missing price must fail."""
    v_key = "test|gadget|none|none|none|none"
    db.create_user("u_t", "gadget@example.com", "hash", tier="free")
    db.add_tracked_product("u_t", v_key, target_price=500.0)

    # Attempting to record price <= 0 should be treated as failure or rejected
    res = db.record_price_refresh_observation(
        variant_key=v_key,
        price=0.0,
        store_id="test_store",
        url="https://example.com",
    )
    assert res["success"] is False
    sched = db.get_tracked_product_schedule(v_key)
    assert sched["last_successful_refresh_at"] is None
    assert sched["last_observed_price"] is None


def test_state_persistence_across_backend_restarts():
    """Requirement: Scheduling state persists across backend restarts."""
    v_key = "asus|rog zephyrus g14|16gb|1tb|white|none"
    db.create_user("u_rog", "rog@example.com", "hash", tier="ultra")
    db.add_tracked_product("u_rog", v_key, target_price=135000.0)

    t_obs = datetime.now(timezone.utc).isoformat()
    db.record_successful_refresh(
        variant_key=v_key,
        price=139990.0,
        store_id="amazon_in",
        url="https://amazon.in/dp/B0ROG",
        now_iso=t_obs,
    )

    # Simulate backend restart by calling db.init_db() again and reading
    db.init_db()
    sched = db.get_tracked_product_schedule(v_key)
    assert sched is not None
    assert sched["last_observed_price"] == 139990.0
    assert sched["last_successful_refresh_at"] == t_obs
    assert sched["effective_tier"] == "ultra"
    assert sched["refresh_interval_hours"] == 3.0


@pytest.mark.asyncio
async def test_concurrent_refresh_deduplication():
    """Requirement: Cache successful observations and deduplicate concurrent refresh requests.
    Multiple callers requesting refresh for the same variant at once must only trigger ONE search.
    """
    from app.services.tier_scheduler import refresh_variant_price
    from app.models import (
        Availability, ConfidenceBreakdown, DealVerdict, ExtractionMethod, FakeDiscountFlag,
        HistoryStats, NormalizedOffer, NormalizedSpecs, ParsedIntent, ScoredOffer, SearchResponse, VariantResult
    )

    v_key = "apple|ipad air m2|128gb|none|blue|none"
    db.create_user("u_ipad", "ipad@example.com", "hash", tier="pro")
    db.add_tracked_product("u_ipad", v_key, target_price=55000.0)

    call_count = 0

    async def fake_search(q, use_cache=False):
        nonlocal call_count
        call_count += 1
        await asyncio.sleep(0.05)  # simulate network
        specs = NormalizedSpecs(brand="Apple", model="iPad Air M2")
        hist = HistoryStats(days_of_data=30, avg_30d=59000.0, low_90d=56000.0)
        fake_flag = FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=0.0)
        conf = ConfidenceBreakdown(
            freshness_weight=1.0, extraction_weight=1.0, match_weight=1.0, source_status_weight=1.0, overall=0.9
        )
        offer = NormalizedOffer(
            offer_id="off_ipad_1",
            store_id="amazon_in",
            store_name="Amazon.in",
            source_title="Apple iPad Air 128GB",
            url="https://amazon.in/dp/B0IPAD",
            price=54000.0,
            final_price=54000.0,
            availability=Availability.IN_STOCK,
            specs=specs,
            extraction_method=ExtractionMethod.STRUCTURED_DATA,
            checked_at=datetime.now(timezone.utc),
        )
        scored = ScoredOffer(
            offer=offer,
            history=hist,
            fake_discount=fake_flag,
            confidence=conf,
            verdict=DealVerdict.BUY,
            explanation="Verified price",
            subscores={},
            evidence={},
        )
        vr = VariantResult(
            variant_key=v_key,
            canonical_title="Apple iPad Air M2",
            specs=specs,
            best_offer=scored,
            all_offers=[scored],
            total_offers=1,
            sources_checked=1,
        )
        return SearchResponse(
            query=q,
            parsed_intent=ParsedIntent(raw_query=q),
            results=[vr],
            total_matches=1,
            sources_checked=1,
            sources_successful=1,
        )

    with patch("app.services.tier_scheduler.run_search_with_fallback", side_effect=fake_search):
        # Fire 5 concurrent refresh requests for the same variant
        tasks = [refresh_variant_price(v_key, force=True) for _ in range(5)]
        results = await asyncio.gather(*tasks)

        # All 5 return success
        for r in results:
            assert r["success"] is True
            assert r["price"] == 54000.0

        # But run_search_with_fallback was called ONLY ONCE due to in-flight deduplication!
        assert call_count == 1


@pytest.mark.asyncio
async def test_refresh_due_tracked_products_runner_and_alerts():
    """Requirement: Queue due products, stagger jobs, and check user alerts without duplicate retailer calls."""
    from app.services.tier_scheduler import refresh_due_tracked_products
    from app.models import (
        Availability, ConfidenceBreakdown, DealVerdict, ExtractionMethod, FakeDiscountFlag,
        HistoryStats, NormalizedOffer, NormalizedSpecs, ParsedIntent, ScoredOffer, SearchResponse, VariantResult
    )

    v_key1 = "google|pixel 9|128gb|none|obsidian|none"
    v_key2 = "google|pixel 8a|128gb|none|aloe|none"

    # User A tracks v_key1 (target 75,000)
    db.create_user("u_a", "usera@example.com", "hash", tier="pro")
    db.add_tracked_product("u_a", v_key1, target_price=75000.0)

    # User B ALSO tracks v_key1 (target 76,000)
    db.create_user("u_b", "userb@example.com", "hash", tier="pro")
    db.add_tracked_product("u_b", v_key1, target_price=76000.0)

    # User C tracks v_key2 (target 45,000)
    db.create_user("u_c", "userc@example.com", "hash", tier="ultra")
    db.add_tracked_product("u_c", v_key2, target_price=45000.0)

    searched_queries = []

    async def fake_search(q, use_cache=False):
        searched_queries.append(q)
        await asyncio.sleep(0.01)
        if "pixel 9" in q.lower():
            v_curr = v_key1
            price = 72000.0
        else:
            v_curr = v_key2
            price = 42000.0

        offer = NormalizedOffer(
            offer_id="off_test",
            store_id="flipkart",
            store_name="Flipkart",
            source_title=q,
            url="https://flipkart.com/item",
            price=price,
            final_price=price,
            availability=Availability.IN_STOCK,
            specs=NormalizedSpecs(brand="Google", model=q),
            extraction_method=ExtractionMethod.STRUCTURED_DATA,
            checked_at=datetime.now(timezone.utc),
        )
        conf = ConfidenceBreakdown(
            freshness_weight=1.0, extraction_weight=1.0, match_weight=1.0, source_status_weight=1.0, overall=0.9
        )
        scored = ScoredOffer(
            offer=offer,
            history=HistoryStats(days_of_data=10),
            fake_discount=FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=0.0),
            confidence=conf,
            verdict=DealVerdict.BUY,
            explanation="Price drop",
        )
        vr = VariantResult(
            variant_key=v_curr,
            canonical_title=q,
            specs=NormalizedSpecs(brand="Google", model=q),
            best_offer=scored,
            all_offers=[scored],
            total_offers=1,
            sources_checked=1,
        )
        return SearchResponse(
            query=q,
            parsed_intent=ParsedIntent(raw_query=q),
            results=[vr],
            total_matches=1,
            sources_checked=1,
            sources_successful=1,
        )

    with patch("app.services.tier_scheduler.run_search_with_fallback", side_effect=fake_search):
        sweep_res = await refresh_due_tracked_products(max_batch=10)
        assert sweep_res["status"] == "completed"
        assert sweep_res["refreshed"] == 2  # exactly 2 variants refreshed (v_key1 and v_key2)

        # v_key1 was tracked by BOTH User A and User B, but queried only ONCE
        pixel9_queries = [q for q in searched_queries if "pixel 9" in q.lower()]
        assert len(pixel9_queries) == 1

        # Check notifications: BOTH User A and User B received notifications!
        notifications_a = db.get_pending_notifications("u_a")
        notifications_b = db.get_pending_notifications("u_b")
        notifications_c = db.get_pending_notifications("u_c")

        assert len(notifications_a) == 1
        assert "dropped to ₹72,000" in notifications_a[0]["message"]
        assert len(notifications_b) == 1
        assert "dropped to ₹72,000" in notifications_b[0]["message"]
        assert len(notifications_c) == 1
        assert "dropped to ₹42,000" in notifications_c[0]["message"]


def test_track_mine_api_returns_tier_scheduling_fields():
    """Verify GET /api/v1/track/mine returns last verified update, next scheduled refresh, and fresh/stale state."""
    client = TestClient(app)

    # 1. Sign up user & upgrade to pro
    res = client.post("/api/v1/auth/signup", json={"email": "proapi@example.com", "password": "password123"})
    token = res.json()["token"]
    user_id = res.json()["user_id"]
    db.update_user_tier(user_id, "pro")
    headers = {"Authorization": f"Bearer {token}"}

    v_key = "oneplus|12|256gb|none|green|none"
    client.post("/api/v1/track", json={"variant_key": v_key, "target_price": 60000.0}, headers=headers)

    # 2. Query mine
    res_mine = client.get("/api/v1/track/mine", headers=headers)
    assert res_mine.status_code == 200
    tracked_items = res_mine.json()["tracked"]
    assert len(tracked_items) == 1
    item = tracked_items[0]
    assert item["variant_key"] == v_key
    assert item["effective_tier"] == "pro"
    assert item["refresh_interval_hours"] == 8.0
    assert "next_eligible_refresh_at" in item
    assert "last_successful_refresh_at" in item
    assert "refresh_status" in item
    assert "is_stale" in item

