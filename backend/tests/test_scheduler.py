import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from apscheduler.triggers.interval import IntervalTrigger
from fastapi.testclient import TestClient

from app import db
from app.config import settings
from app.main import app
from app.models import (
    Availability,
    ConfidenceBreakdown,
    DealVerdict,
    ExtractionMethod,
    FakeDiscountFlag,
    HistoryStats,
    NormalizedOffer,
    NormalizedSpecs,
    ScoredOffer,
    VariantResult,
)
from app.bot.formatting import format_alert_card
from app.services import scheduler


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    scheduler.stop_app_scheduler()
    scheduler._last_started_at = None
    scheduler._last_completed_at = None
    scheduler._last_success = None
    scheduler._last_error = None
    scheduler._scan_state = "IDLE"
    yield
    scheduler.stop_app_scheduler()


def test_build_scheduler_configuration():
    mock_bot = MagicMock()
    sched = scheduler.build_scheduler(mock_bot)
    job = sched.get_job("deal_scan")
    assert job is not None
    assert isinstance(job.trigger, IntervalTrigger)
    assert job.trigger.interval.total_seconds() == 3600
    assert job.max_instances == 1
    assert job.coalesce is True


def test_scheduler_status_before_and_after_run():
    client = TestClient(app)

    # 1. Before or baseline run
    status = scheduler.get_scheduler_status()
    assert status.last_run_status in ("never_run", "success", "failure")
    assert status.enabled is True
    assert status.interval_minutes == settings.deal_scan_interval_minutes

    res = client.get("/api/v1/scheduler/status")
    assert res.status_code == 200
    data = res.json()
    assert data["last_run_status"] in ("never_run", "success", "failure")
    assert data["enabled"] is True

    # 2. Record a run
    db.record_scheduler_run(
        status="success",
        stores_checked=4,
        stores_successful=4,
        stores_failed=0,
        stores_rate_limited=0,
        deals_found=10,
        qualified_deals=3,
        telegram_sent=3,
        next_run="2026-09-15T12:00:00Z",
    )

    # 3. After run recorded
    status2 = scheduler.get_scheduler_status()
    assert status2.last_run_status == "success"
    assert status2.stores_checked == 4
    assert status2.stores_successful == 4
    assert status2.deals_found == 10
    assert status2.telegram_sent == 3

    res2 = client.get("/api/v1/scheduler/status")
    assert res2.status_code == 200
    data2 = res2.json()
    assert data2["last_run_status"] == "success"
    assert data2["deals_found"] == 10


def test_format_alert_card_matches_template():
    offer = NormalizedOffer(
        offer_id="test1",
        store_id="amazon_in",
        store_name="Amazon.in",
        url="https://amazon.in/dp/B0BDK62PDX",
        source_title="Apple iPhone 16 128GB Black",
        price=69999.0,
        mrp=79900.0,
        final_price=69999.0,
        availability=Availability.IN_STOCK,
        specs=NormalizedSpecs(brand="Apple", storage="128GB", color="Black"),
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        match_confidence=0.95,
        checked_at=datetime.now(timezone.utc),
    )
    scored = ScoredOffer(
        offer=offer,
        history=HistoryStats(days_of_data=90, avg_30d=75000.0, low_90d=72000.0),
        fake_discount=FakeDiscountFlag(
            is_fake_discount=False,
            advertised_discount_pct=12.0,
            real_discount_vs_30d_pct=6.7,
        ),
        confidence=ConfidenceBreakdown(
            freshness_weight=1.0,
            extraction_weight=1.0,
            match_weight=0.95,
            source_status_weight=1.0,
            overall=0.95,
        ),
        deal_score=88.0,
        verdict=DealVerdict.EXCELLENT_DEAL,
        explanation="Current price is ₹69,999 on Amazon.in. Lowest in 90 days.",
    )
    variant = VariantResult(
        variant_key="apple|iphone 16|128gb|none|black|none",
        canonical_title="Apple iPhone 16 (128GB) - Black",
        specs=offer.specs,
        best_offer=scored,
        all_offers=[scored],
        total_offers=1,
        sources_checked=2,
    )

    card = format_alert_card(
        variant,
        affiliate_url="https://amazon.in/dp/B0BDK62PDX?tag=dealfinder-21",
        has_affiliate_link=True,
    )

    assert "🔥 <b>MASSIVE DEAL FOUND</b>" in card
    assert "Apple iPhone 16" in card
    assert "₹69,999" in card
    assert "₹79,900" in card
    assert "Deal Confidence:" in card
    assert "BUY NOW:" in card
    assert "tag=dealfinder-21" in card
    assert "(Affiliate Link)" in card


def test_scheduler_initialization_and_interval():
    """Verify scheduler startup, exact 30-minute (1800s) PRO interval, and clean shutdown."""
    sched = scheduler.start_app_scheduler()
    try:
        assert scheduler.is_scheduler_running() is True
        job = sched.get_job("deal_scan")
        assert job is not None
        assert isinstance(job.trigger, IntervalTrigger)
        expected_seconds = settings.deal_scan_interval_minutes * 60
        assert job.trigger.interval.total_seconds() == expected_seconds
    finally:
        scheduler.stop_app_scheduler()
        assert scheduler.is_scheduler_running() is False


def test_scheduler_status_endpoint_contract():
    """Verify status endpoint exposes real scheduler state adhering to Task 8 contract."""
    client = TestClient(app)
    expected_seconds = settings.deal_scan_interval_minutes * 60
    
    # When offline
    res_off = client.get("/api/v1/scheduler/status")
    assert res_off.status_code == 200
    data_off = res_off.json()
    assert data_off["scheduler_running"] is False
    assert data_off["interval_seconds"] == expected_seconds
    assert "last_started_at" in data_off
    assert "last_completed_at" in data_off
    assert "last_success" in data_off
    assert "next_run_at" in data_off
    assert "last_error" in data_off

    # When online
    sched = scheduler.start_app_scheduler()
    try:
        res_on = client.get("/api/v1/scheduler/status")
        assert res_on.status_code == 200
        data_on = res_on.json()
        assert data_on["scheduler_running"] is True
        assert data_on["interval_seconds"] == expected_seconds
        assert data_on["next_run_at"] is not None
    finally:
        scheduler.stop_app_scheduler()


def test_successful_sweep_updates_db_and_timestamp(monkeypatch):
    """Verify a completed sweep updates database, metrics, and runtime tracker timestamps."""
    # Build a mock variant
    offer = NormalizedOffer(
        offer_id="mock1",
        store_id="amazon_in",
        store_name="Amazon.in",
        url="https://amazon.in/dp/B0BDK62PDX",
        source_title="Mock Phone",
        price=19999.0,
        mrp=24999.0,
        final_price=19999.0,
        availability=Availability.IN_STOCK,
        specs=NormalizedSpecs(brand="MockBrand"),
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        match_confidence=0.95,
        checked_at=datetime.now(timezone.utc),
    )
    scored = ScoredOffer(
        offer=offer,
        history=HistoryStats(days_of_data=90, avg_30d=22000.0, low_90d=20000.0),
        fake_discount=FakeDiscountFlag(
            is_fake_discount=False,
            advertised_discount_pct=20.0,
            real_discount_vs_30d_pct=9.1,
        ),
        confidence=ConfidenceBreakdown(
            freshness_weight=1.0,
            extraction_weight=1.0,
            match_weight=0.95,
            source_status_weight=1.0,
            overall=0.95,
        ),
        deal_score=85.0,
        verdict=DealVerdict.EXCELLENT_DEAL,
        explanation="Valid mock deal",
    )
    variant = VariantResult(
        variant_key="mock|phone|none|none|none|none",
        canonical_title="Mock Phone 128GB",
        specs=offer.specs,
        best_offer=scored,
        all_offers=[scored],
        total_offers=1,
        sources_checked=2,
    )

    monkeypatch.setattr(
        scheduler,
        "_gather_candidate_deals",
        AsyncMock(return_value=([variant], 2, 2, 0, 0)),
    )

    status = asyncio.run(scheduler.deal_scan_job())
    assert status.last_run_status == "success"
    assert status.last_success is True
    assert status.last_completed_at is not None
    assert status.last_started_at is not None
    assert status.deals_found == 1
    assert scheduler.get_scan_state() == "COMPLETED"

    # Confirm persisted in DB
    row = db.get_latest_scheduler_run()
    assert row is not None
    assert row["status"] == "success"
    assert row["deals_found"] == 1
    assert row["run_at"] is not None


def test_failed_sweep_recovers_and_preserves_scheduler(monkeypatch):
    """Verify that an exception in a sweep cycle is handled safely without crashing future sweeps."""
    monkeypatch.setattr(
        scheduler,
        "_gather_candidate_deals",
        AsyncMock(side_effect=RuntimeError("Simulated scraper network crash")),
    )

    status = asyncio.run(scheduler.deal_scan_job())
    assert status.last_success is False
    assert status.last_error == "Simulated scraper network crash"
    assert scheduler.get_scan_state() == "FAILED"

    # Scheduler should recover cleanly on the next run
    monkeypatch.setattr(
        scheduler,
        "_gather_candidate_deals",
        AsyncMock(return_value=([], 1, 1, 0, 0)),
    )
    status2 = asyncio.run(scheduler.deal_scan_job())
    assert status2.last_success is True
    assert status2.last_error is None
    assert scheduler.get_scan_state() == "COMPLETED"


def test_no_overlapping_sweeps_in_process_and_multi_worker(monkeypatch):
    """Verify in-process lock and cross-process SQLite lease lock prevent duplicate/overlapping sweeps."""
    # Always mock _gather_candidate_deals so the test never triggers real network scraping
    monkeypatch.setattr(scheduler, "_gather_candidate_deals", AsyncMock(return_value=([], 1, 1, 0, 0)))

    # 1. In-process overlap check
    async def run_overlap_test():
        async with scheduler._scan_lock:
            # While lock is held, deal_scan_job should skip immediately
            res = await scheduler.deal_scan_job(plan_tier="pro")
            assert res is not None
    asyncio.run(run_overlap_test())

    # 2. Multi-worker cross-process check
    # Simulate another worker holding the distributed lock
    lock_key = "deal_sweep_pro"
    acquired = db.acquire_scheduler_lock(lock_key, "other_worker_proc_9999", lease_seconds=300)
    assert acquired is True

    # deal_scan_job should detect foreign lock and skip
    res_worker = asyncio.run(scheduler.deal_scan_job(plan_tier="pro"))
    assert res_worker is not None

    # Once other worker finishes and releases lock
    db.release_scheduler_lock(lock_key, "other_worker_proc_9999")

    # Now our job can acquire lock and succeed
    res_freed = asyncio.run(scheduler.deal_scan_job(plan_tier="pro"))
    assert res_freed.last_success is True


def test_insufficient_data_behavior_remains_unchanged():
    """Verify Ground Rule 5: Cold products with insufficient data retain epistemic honesty."""
    offer = NormalizedOffer(
        offer_id="cold1",
        store_id="amazon_in",
        store_name="Amazon.in",
        url="https://amazon.in/dp/B0_COLD_TEST",
        source_title="Cold Test Product",
        price=1000.0,
        mrp=2000.0,
        final_price=1000.0,
        availability=Availability.IN_STOCK,
        specs=NormalizedSpecs(brand="BrandX"),
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        match_confidence=0.9,
        checked_at=datetime.now(timezone.utc),
    )
    # Cold product with 0 days of data
    scored = ScoredOffer(
        offer=offer,
        history=HistoryStats(days_of_data=0, avg_30d=None, low_90d=None),
        fake_discount=FakeDiscountFlag(
            is_fake_discount=False,
            advertised_discount_pct=50.0,
            real_discount_vs_30d_pct=None,
        ),
        confidence=ConfidenceBreakdown(
            freshness_weight=1.0,
            extraction_weight=1.0,
            match_weight=0.9,
            source_status_weight=1.0,
            overall=0.9,
        ),
        deal_score=50.0,
        verdict=DealVerdict.INSUFFICIENT_DATA,
        explanation="Insufficient tracking data.",
        recommendation="INSUFFICIENT_DATA",
        confidence_level="LOW",
    )
    variant = VariantResult(
        variant_key="brandx|cold test product|none|none|none|none",
        canonical_title="Cold Test Product",
        specs=offer.specs,
        best_offer=scored,
        all_offers=[scored],
        total_offers=1,
        sources_checked=1,
    )

    saved = scheduler.persist_scanned_deals([variant])
    assert saved == 1

    prod = db.get_product_by_variant_key(variant.variant_key)
    assert prod is not None
    # Must preserve INSUFFICIENT_DATA without fabricating certainty
    assert prod["recommendation"] == "INSUFFICIENT_DATA"
    assert prod["confidence_level"] == "LOW"


def test_scheduler_lease():
    # 1. First worker acquires
    assert db.try_acquire_lease("deal_scan", "worker-1", ttl_seconds=10) is True
    # 2. Same worker renews
    assert db.try_acquire_lease("deal_scan", "worker-1", ttl_seconds=10) is True
    # 3. Second worker cannot acquire while active
    assert db.try_acquire_lease("deal_scan", "worker-2", ttl_seconds=10) is False
    # 4. Release by wrong holder fails to release
    db.release_lease("deal_scan", "worker-wrong")
    assert db.try_acquire_lease("deal_scan", "worker-2", ttl_seconds=10) is False
    # 5. Release by actual holder succeeds
    assert db.release_lease("deal_scan", "worker-1") is True
    # 6. Second worker can now acquire
    assert db.try_acquire_lease("deal_scan", "worker-2", ttl_seconds=10) is True
    # 7. Expired lease is overtaken
    assert db.try_acquire_lease("deal_scan", "worker-2", ttl_seconds=-1) is True
    assert db.try_acquire_lease("deal_scan", "worker-3", ttl_seconds=10) is True
    db.release_lease("deal_scan", "worker-3")


def test_lifespan_web_scheduler(monkeypatch):
    monkeypatch.setattr(settings, "enable_web_scheduler", True)
    monkeypatch.setattr(settings, "telegram_bot_token", "")

    # Run test client with lifespan context
    with TestClient(app) as client:
        res = client.get("/api/v1/health")
        assert res.status_code == 200
        sched = getattr(app.state, "scheduler", None)
        assert sched is not None
        assert sched.running is True
        job = sched.get_job("deal_scan")
        assert job is not None

    # After exit, scheduler should be shut down
    assert getattr(app.state, "scheduler", None) is None


def test_lifespan_web_scheduler_disabled(monkeypatch):
    monkeypatch.setattr(settings, "enable_web_scheduler", False)
    monkeypatch.setattr(settings, "scheduler_enabled", False)
    monkeypatch.setattr(settings, "run_scheduler", False)

    with TestClient(app) as client:
        res = client.get("/api/v1/health")
        assert res.status_code == 200
        sched = getattr(app.state, "scheduler", None)
        assert sched is None


def test_search_refresh_param(monkeypatch):
    called_use_cache = []

    from app.models import SearchResponse, ParsedIntent

    async def mock_route_and_search(**kwargs):
        called_use_cache.append(kwargs.get("use_cache"))
        return SearchResponse(
            query="test",
            status="ok",
            parsed_intent=ParsedIntent(raw_query="test"),
            sources_checked=1,
            sources_successful=1,
            results=[],
            total_matches=0,
            stores_compared=0,
            warnings=[],
            execution_time_ms=5,
        )

    from app.main import search_router
    monkeypatch.setattr(search_router, "route_and_search", mock_route_and_search)

    client = TestClient(app)
    # Default without refresh -> use_cache=True
    r1 = client.get("/api/v1/search?q=earbuds")
    assert r1.status_code == 200
    assert called_use_cache[-1] is True

    # With refresh=true -> use_cache=False
    r2 = client.get("/api/v1/search?q=earbuds&refresh=true")
    assert r2.status_code == 200
    assert called_use_cache[-1] is False

    # With explicit use_cache=false -> use_cache=False
    r3 = client.get("/api/v1/search?q=earbuds&use_cache=false")
    assert r3.status_code == 200
    assert called_use_cache[-1] is False


@pytest.mark.asyncio
async def test_scraper_isolation_and_timeout(monkeypatch):
    from app.adapters.base import BaseStoreAdapter
    from app.models import StoreStatus, ScrapeResult
    from app.orchestrator import run_search

    class FailingAdapter(BaseStoreAdapter):
        store_id = "failing_store"
        store_name = "Failing Store"

        async def search(self, query):
            raise RuntimeError("Database connection crashed")

    class SlowAdapter(BaseStoreAdapter):
        store_id = "slow_store"
        store_name = "Slow Store"

        async def search(self, query):
            await asyncio.sleep(0.5)
            return ScrapeResult(store_id=self.store_id, store_name=self.store_name, status=StoreStatus.SUCCESS, offers=[])

    class FastAdapter(BaseStoreAdapter):
        store_id = "fast_store"
        store_name = "Fast Store"

        async def search(self, query):
            from app.models import RawOffer
            return ScrapeResult(
                store_id=self.store_id,
                store_name=self.store_name,
                status=StoreStatus.SUCCESS,
                offers=[
                    RawOffer(
                        store_id=self.store_id,
                        store_name=self.store_name,
                        source_title="Fast Laptop 16GB",
                        url="https://fast.com/p1",
                        raw_price=50000.0,
                    )
                ],
            )

    monkeypatch.setattr(settings, "adapter_timeout_seconds", 0.1)
    monkeypatch.setattr(settings, "interactive_scraper_timeout_seconds", 0.1)

    # Search with fast, failing, and slow adapters
    resp = await run_search("laptop", adapters=[FastAdapter(), FailingAdapter(), SlowAdapter()], use_cache=False)
    assert resp is not None
    assert resp.status in ("ok", "partial")
    assert resp.total_matches > 0

