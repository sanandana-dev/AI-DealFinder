import pytest
from datetime import datetime, timezone

from app import db
from app.bot.handlers import _clean_natural_query
from app.models import (
    Availability,
    ExtractionMethod,
    RawOffer,
    ScrapeResult,
    SearchResponse,
    StoreStatus,
    UnifiedProductItem,
    UnifiedProductOffer,
)
from app.services.scheduler import get_scan_state, get_scheduler_status
from app.services.unified_search import UnifiedProductSearchService, unified_search_service
from app.adapters.base import BaseStoreAdapter
from app.orchestrator import run_search


class MockStoreAAdapter(BaseStoreAdapter):
    store_id = "store_a"
    store_name = "Store A"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        return ScrapeResult(
            store_id=self.store_id,
            status=StoreStatus.SUCCESS,
            offers=[
                RawOffer(
                    store_id="store_a",
                    store_name="Store A",
                    source_title="Samsung Galaxy M17 5G (128GB, Black)",
                    url="https://storea.in/dp/samsung-m17-128gb",
                    raw_price=12999.0,
                    mrp=15999.0,
                    currency="INR",
                    availability=Availability.IN_STOCK,
                    extraction_method=ExtractionMethod.STRUCTURED_DATA,
                )
            ],
        )


class MockStoreBAdapter(BaseStoreAdapter):
    store_id = "store_b"
    store_name = "Store B"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        return ScrapeResult(
            store_id=self.store_id,
            status=StoreStatus.SUCCESS,
            offers=[
                RawOffer(
                    store_id="store_b",
                    store_name="Store B",
                    source_title="Samsung M17 5G 128 GB Black",
                    url="https://storeb.in/item/samsung-m17",
                    raw_price=13499.0,
                    mrp=15999.0,
                    currency="INR",
                    availability=Availability.IN_STOCK,
                    extraction_method=ExtractionMethod.CSS_SELECTOR,
                )
            ],
        )


def test_search_response_canonical_fields():
    resp = SearchResponse(
        query="Samsung M17 5G",
        status="success",
        search_time_ms=150,
        stores_compared=2,
        best_price=12999.0,
        products=[
            UnifiedProductItem(
                title="Samsung Galaxy M17 5G (128GB, Black)",
                brand="Samsung",
                model="galaxy-m17-5g",
                price=12999.0,
                mrp=15999.0,
                discount_percent=18.75,
                currency="INR",
                store="Store A",
                store_url="https://storea.in/dp/samsung-m17",
                availability="in_stock",
                deal_score=82.0,
                price_confidence=0.92,
                last_checked=datetime.now(timezone.utc).isoformat(),
                source="store_a",
                stores_compared=2,
                best_price=12999.0,
                all_store_offers=[
                    UnifiedProductOffer(
                        store="Store A",
                        store_id="store_a",
                        price=12999.0,
                        mrp=15999.0,
                        discount_percent=18.75,
                        store_url="https://storea.in/dp/samsung-m17",
                        availability="in_stock",
                        last_checked=datetime.now(timezone.utc).isoformat(),
                    ),
                    UnifiedProductOffer(
                        store="Store B",
                        store_id="store_b",
                        price=13499.0,
                        mrp=15999.0,
                        discount_percent=15.63,
                        store_url="https://storeb.in/dp/samsung-m17",
                        availability="in_stock",
                        last_checked=datetime.now(timezone.utc).isoformat(),
                    ),
                ],
            )
        ],
        parsed_intent={"raw_query": "Samsung M17 5G"},
        sources_checked=2,
        sources_successful=2,
        total_matches=1,
        results=[],
    )
    assert resp.status == "success"
    assert resp.search_time_ms == 150
    assert resp.stores_compared == 2
    assert resp.best_price == 12999.0
    assert len(resp.products) == 1
    assert len(resp.products[0].all_store_offers) == 2


@pytest.mark.asyncio
async def test_unified_search_service_empty_query():
    svc = UnifiedProductSearchService()
    resp = await svc.search_product("")
    assert resp.status == "no_results"
    assert resp.total_matches == 0


@pytest.mark.asyncio
async def test_multi_store_matching_and_price_comparison():
    adapters = [MockStoreAAdapter(), MockStoreBAdapter()]
    resp = await run_search("Samsung M17 5G 128GB", adapters, use_cache=False)

    assert resp.total_matches == 1
    matched = resp.results[0]
    # Verify strict matching merged both into the same variant
    assert matched.total_offers == 2
    assert len(matched.all_offers) == 2

    # Verify best offer is the cheaper Store A
    assert matched.best_offer.offer.store_id == "store_a"
    assert matched.best_offer.offer.final_price == 12999.0

    # Verify canonical unified products list is populated
    assert len(resp.products) == 1
    prod = resp.products[0]
    assert prod.brand == "Samsung"
    assert prod.best_price == 12999.0
    assert len(prod.all_store_offers) == 2
    assert resp.stores_compared == 2


def test_telegram_natural_language_cleanup():
    assert _clean_natural_query("find samsung m17 5g") == "samsung m17 5g"
    assert _clean_natural_query("best price for sony headphones") == "sony headphones"
    assert _clean_natural_query("compare prices for iPhone 16 128GB") == "iPhone 16 128GB"
    assert _clean_natural_query("/search Samsung M17") == "Samsung M17"
    assert _clean_natural_query("/deal iPhone 16") == "iPhone 16"
    assert _clean_natural_query("where can i buy macbook air m3") == "macbook air m3"


@pytest.mark.asyncio
async def test_telegram_comparison_formatting():
    adapters = [MockStoreAAdapter(), MockStoreBAdapter()]
    resp = await run_search("Samsung M17 5G 128GB", adapters, use_cache=False)

    cards = unified_search_service.format_telegram_comparison(resp, max_products=1)
    assert len(cards) == 1
    text, markup = cards[0]

    assert "Price Comparison" in text
    assert "Store A" in text
    assert "Store B" in text
    assert "₹12,999" in text
    assert "₹13,499" in text
    assert "Best Price:</b> ₹12,999" in text
    assert "Stores Compared:</b> 2" in text


def test_telegram_user_tracking():
    db.init_db()
    uid = 987654321
    db.upsert_telegram_user(
        telegram_user_id=uid,
        username="test_deal_hunter",
        first_name="Deal",
        last_name="Hunter",
    )
    user = db.get_telegram_user(uid)
    assert user is not None
    assert user["telegram_user_id"] == uid
    assert user["username"] == "test_deal_hunter"
    assert user["search_count"] >= 1

    # Second update increments search count
    db.upsert_telegram_user(telegram_user_id=uid)
    user_updated = db.get_telegram_user(uid)
    assert user_updated["search_count"] == user["search_count"] + 1


def test_scheduler_safe_status_without_crash():
    state = get_scan_state()
    assert state in ("IDLE", "RUNNING", "COMPLETED", "FAILED")
    status = get_scheduler_status()
    assert status.enabled is True
