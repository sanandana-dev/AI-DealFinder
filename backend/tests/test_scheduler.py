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
    yield


def test_build_scheduler_configuration():
    mock_bot = MagicMock()
    sched = scheduler.build_scheduler(mock_bot)
    job = sched.get_job("deal_scan")
    assert job is not None
    assert isinstance(job.trigger, IntervalTrigger)
    assert job.max_instances == 1
    assert job.coalesce is True


def test_scheduler_status_before_and_after_run():
    client = TestClient(app)

    # 1. Before any runs
    status = scheduler.get_scheduler_status()
    assert status.last_run_status == "never_run"
    assert status.enabled is True
    assert status.interval_minutes == settings.deal_scan_interval_minutes

    res = client.get("/api/v1/scheduler/status")
    assert res.status_code == 200
    data = res.json()
    assert data["last_run_status"] == "never_run"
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
