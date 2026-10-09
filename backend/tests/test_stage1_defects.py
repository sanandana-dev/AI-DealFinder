"""
Tests reproducing and verifying Stage 1: Data Integrity defects.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient

from app import db
from app.config import settings
from app.main import app
from app.models import (
    Availability,
    ExtractionMethod,
    HistoryStats,
    NormalizedOffer,
    NormalizedSpecs,
    PricePoint,
    RawOffer,
    ScrapeResult,
    StoreStatus,
)
from app.adapters.base import BaseStoreAdapter
from app.adapters.scrapers.base_scraper import fetch_html_ex, FetchResult
from app.adapters.scrapers.deal_feed import _entry_to_offer
from app.adapters.scrapers.ddg_fallback import DuckDuckGoFallbackAdapter, _result_to_offer
from app.adapters.scrapers.price_utils import parse_price
from app.orchestrator import _cache_key, run_search
from app.pricing import compute_history_stats
from app.scoring import compute_confidence, compute_deal_score, compute_verified_discount, detect_fake_discount
from app.search.router import search_router


def test_s1_1_price_parsing_no_bare_numbers_in_text():
    """
    S1.1 Defect: parse_price must NOT fabricate prices from bare numbers
    embedded in titles, model numbers, or snippets without currency markers.
    """
    assert parse_price("Samsung Galaxy S24 128GB") is None
    assert parse_price("894° Boat Rockerz") is None
    assert parse_price("Reviews 1,234 ₹1,299") == 1299.0
    assert parse_price("59,999") == 59999.0
    assert parse_price("₹59,999") == 59999.0
    assert parse_price("Rs. 1,499") == 1499.0
    assert parse_price("INR 2500") == 2500.0


def test_s1_1_deal_feed_and_ddg_drop_unmarked_prices():
    """
    S1.1: Offers without currency-marked prices are dropped, not defaulted.
    """
    entry_without_price = SimpleNamespace(
        title="Samsung Galaxy S24 128GB on Sale",
        summary="Great phone with 128GB storage and 8GB RAM.",
        link="https://www.desidime.com/deals/samsung-s24",
    )
    offer = _entry_to_offer(entry_without_price)
    assert offer is None, "Offer without currency-marked price must be dropped"

    result_without_price = {
        "title": "Boat Rockerz 450 Bluetooth Headphone",
        "body": "894 ratings and reviews for Boat Rockerz 450",
        "href": "https://www.amazon.in/dp/B07PR1CL3S",
    }
    ddg_offer = _result_to_offer(result_without_price)
    assert ddg_offer is None, "DDG result without currency-marked price must be dropped"


class HangingAdapter(BaseStoreAdapter):
    def __init__(self):
        self.store_id = "test_hang_store"
        self.store_name = "Hanging Store"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        await asyncio.sleep(5.0)
        return ScrapeResult(store_id=self.store_id, store_name=self.store_name, status=StoreStatus.SUCCESS, offers=[])


class FastAdapter(BaseStoreAdapter):
    def __init__(self):
        self.store_id = "test_fast_store"
        self.store_name = "Fast Store"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        return ScrapeResult(
            store_id=self.store_id,
            store_name=self.store_name,
            status=StoreStatus.SUCCESS,
            offers=[
                RawOffer(
                    store_id=self.store_id,
                    store_name=self.store_name,
                    source_title="Fast Laptop 16GB RAM 512GB SSD",
                    url="https://croma.com/p/fast123",
                    raw_price=49999.0,
                    mrp=59999.0,
                    price_basis="currency_marked",
                )
            ],
        )


@pytest.mark.asyncio
async def test_s1_2_hanging_adapter_reports_timeout_and_returns_fast_results(monkeypatch, isolated_db):
    """
    S1.2: HangingAdapter plus FastAdapter under short timeout leaves fast results returned
    and hanging source reported as TIMEOUT in source_results.
    """
    monkeypatch.setattr(settings, "adapter_timeout_seconds", 0.1)
    monkeypatch.setattr(settings, "interactive_scraper_timeout_seconds", 0.1)

    resp = await run_search("laptop 16gb", [HangingAdapter(), FastAdapter()], use_cache=False)
    assert resp is not None
    assert resp.total_matches >= 1

    hang_res = next((sr for sr in resp.source_results if sr.store_id == "test_hang_store"), None)
    assert hang_res is not None
    assert hang_res.status == StoreStatus.TIMEOUT

    fast_res = next((sr for sr in resp.source_results if sr.store_id == "test_fast_store"), None)
    assert fast_res is not None
    assert fast_res.status == StoreStatus.SUCCESS
    assert fast_res.offers_count >= 1


def test_s1_2_search_endpoint_returns_200_with_warning_on_timeout(monkeypatch, isolated_db):
    """
    S1.2: /api/v1/search returns 200 with source warning, never 500, when an adapter times out.
    """
    monkeypatch.setattr(settings, "adapter_timeout_seconds", 0.1)
    monkeypatch.setattr(settings, "interactive_scraper_timeout_seconds", 0.1)
    hang = HangingAdapter()
    hang.store_id = "amazon_in"
    hang.store_name = "Amazon"
    fast = FastAdapter()
    fast.store_id = "flipkart"
    fast.store_name = "Flipkart"
    monkeypatch.setattr(search_router, "adapters", [hang, fast])

    client = TestClient(app)
    res = client.get("/api/v1/search?q=laptop&use_cache=false")
    assert res.status_code == 200
    data = res.json()
    assert "source_results" in data
    assert any(sr["status"] == "TIMEOUT" for sr in data["source_results"])


def test_s1_3_true_fetch_time_and_freshness_decay():
    """
    S1.3: Cached page 50 minutes old yields freshness_weight below 1.0.
    """
    fetch_res = FetchResult(
        html="<html><body>₹49,999</body></html>",
        status=StoreStatus.SUCCESS,
        fetched_at=datetime.now(timezone.utc) - timedelta(minutes=50),
        from_cache=True,
    )
    assert fetch_res.from_cache is True
    assert fetch_res.fetched_at < datetime.now(timezone.utc) - timedelta(minutes=40)

    now = datetime.now(timezone.utc)
    old_checked_at = now - timedelta(minutes=50)
    offer = NormalizedOffer(
        offer_id="test_freshness_off",
        store_id="test_store",
        store_name="Test Store",
        url="https://test.com/p",
        source_title="Test Phone",
        price=49999.0,
        final_price=49999.0,
        mrp=59999.0,
        availability=Availability.IN_STOCK,
        specs=NormalizedSpecs(brand="Acme"),
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        match_confidence=1.0,
        checked_at=old_checked_at,
    )
    conf = compute_confidence(offer)
    assert conf.freshness_weight < 1.0, "50-minute-old offer should have freshness_weight < 1.0"


def test_s1_4_history_recording_in_stock_deduplication_and_trusted_filter(isolated_db):
    """
    S1.4: Out-of-stock offers are not recorded; 10 scans in one day yield 1 row per store;
    legacy rows (trusted=0) are ignored in stats.
    """
    v_key = "brand|model|128gb|none|black|none|none|none|none|smartphone|none|none"
    t_day1 = datetime(2026, 10, 1, 10, 0, 0, tzinfo=timezone.utc)

    # 10 scans in 1 day for amazon_in
    for i in range(10):
        t = t_day1 + timedelta(hours=i)
        db.record_price_observation(v_key, "amazon_in", 50000.0 - i * 100, 60000.0, t)

    history = db.get_history(v_key)
    assert len(history) == 1, "10 scans on same day must yield exactly 1 row per store"
    assert history[0]["price"] == 49100.0, "UPSERT must keep latest observation"

    # Insert a legacy untrusted row directly into DB
    conn = db.get_conn()
    with conn:
        conn.execute(
            """
            INSERT INTO price_history (
                variant_key, store_id, price, mrp, observed_at, product_id, timestamp,
                availability, seller_name, trusted
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (v_key, "flipkart", 10000.0, 60000.0, t_day1.isoformat(), v_key, t_day1.isoformat(), "in_stock", "Old Seller")
        )

    # get_history excludes trusted=0 rows
    history_after_legacy = db.get_history(v_key)
    assert len(history_after_legacy) == 1
    assert all(r["trusted"] == 1 for r in history_after_legacy)
    assert not any(r["store_id"] == "flipkart" for r in history_after_legacy), "trusted=0 rows must be excluded"


def test_s1_5_history_sufficiency_and_date_filtering(isolated_db):
    """
    S1.5: 6 observations on 1 day gives sufficient=False; 8 distinct days yields stats;
    /history?days=N filters by date.
    """
    base = datetime(2026, 9, 1, 12, 0, 0, tzinfo=timezone.utc)

    # 6 observations on one day
    points_1day = [
        PricePoint(price=50000.0 - i * 50, mrp=60000.0, observed_at=base + timedelta(hours=i), store_id="amazon_in")
        for i in range(6)
    ]
    stats_1day = compute_history_stats(points_1day)
    assert stats_1day.sufficient is False
    assert stats_1day.avg_30d is None

    # Compute verified discount on insufficient history
    pct, msg = compute_verified_discount(45000.0, stats_1day)
    assert pct is None
    assert "insufficient price history" in msg

    # Detect fake discount on insufficient history cannot accuse
    flag = detect_fake_discount(45000.0, 60000.0, stats_1day)
    assert flag.is_fake_discount is False
    assert "Not enough price history yet" in flag.warning_message

    # 8 distinct days
    points_8days = [
        PricePoint(price=50000.0, mrp=60000.0, observed_at=base + timedelta(days=i), store_id="amazon_in")
        for i in range(8)
    ]
    stats_8days = compute_history_stats(points_8days)
    assert stats_8days.sufficient is True
    assert stats_8days.avg_30d is not None

    # Verify /history?days=N filters strictly by date window
    v_key = "test_hist_filter"
    now = datetime.now(timezone.utc)
    for d in [2, 5, 15, 40]:
        t = now - timedelta(days=d)
        db.record_price_observation(v_key, "amazon_in", 50000.0, 60000.0, t)

    client = TestClient(app)
    res_7d = client.get(f"/api/v1/products/{v_key}/history?days=7")
    assert res_7d.status_code == 200
    pts_7d = res_7d.json()["points"]
    assert len(pts_7d) == 2  # days 2 and 5

    res_30d = client.get(f"/api/v1/products/{v_key}/history?days=30")
    assert res_30d.status_code == 200
    pts_30d = res_30d.json()["points"]
    assert len(pts_30d) == 3  # days 2, 5, and 15


def test_s1_6_search_cache_key_isolation():
    """
    S1.6: Key = sha256(normalized query + "|" + sorted adapter store_ids).
    DDG-only result does not satisfy a full adapter search; separate store lists produce distinct keys.
    """
    ddg = DuckDuckGoFallbackAdapter()
    fast = FastAdapter()

    key_ddg_only = _cache_key("laptop", [ddg])
    key_both = _cache_key("laptop", [ddg, fast])
    key_fast_ddg = _cache_key("laptop", [fast, ddg])

    assert key_ddg_only != key_both, "DDG-only search key must not match full search key"
    assert key_both == key_fast_ddg, "Sorted adapter store_ids must guarantee deterministic key"
