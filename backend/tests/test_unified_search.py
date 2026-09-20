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

    # Phase 1: verify match & discount fields
    assert prod.match_confidence is not None
    assert prod.match_method is not None
    assert prod.displayed_discount_pct is not None
    assert prod.cheapest_elsewhere_savings is None  # Store A is already the lowest
    store_b_offer = next(o for o in prod.all_store_offers if o.store_id == "store_b")
    assert store_b_offer.match_confidence is not None
    assert store_b_offer.displayed_discount_pct is not None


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


def test_affiliate_neutrality_invariant():
    """Assert that _pick_best_offer ignores affiliate_url / has_affiliate_link completely."""
    from app.models import (
        NormalizedOffer, NormalizedSpecs, ScoredOffer, Availability,
        ExtractionMethod, HistoryStats, FakeDiscountFlag, ConfidenceBreakdown, DealVerdict
    )
    from app.orchestrator import _pick_best_offer
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    specs = NormalizedSpecs(brand="Apple", model="iPhone 15")
    hist = HistoryStats(days_of_data=30, avg_30d=70000.0, low_90d=68000.0)
    fake_flag = FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=0.0, real_discount_vs_30d_pct=None)
    conf = ConfidenceBreakdown(freshness_weight=1.0, extraction_weight=1.0, match_weight=1.0, source_status_weight=1.0, overall=0.9)

    # Offer A: Lower deal score, but HAS an affiliate link
    offer_a = NormalizedOffer(
        offer_id="offer_a_1",
        store_id="store_a",
        store_name="Store A",
        source_title="iPhone 15",
        url="https://storea.com/item",
        price=71000.0,
        final_price=71000.0,
        availability=Availability.IN_STOCK,
        specs=specs,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=now,
        affiliate_url="https://storea.com/affiliate",
    )
    scored_a = ScoredOffer(
        offer=offer_a,
        history=hist,
        fake_discount=fake_flag,
        confidence=conf,
        deal_score=60.0,
        verdict=DealVerdict.WAIT,
        explanation="Okay deal",
    )

    # Offer B: Higher deal score, NO affiliate link
    offer_b = NormalizedOffer(
        offer_id="offer_b_1",
        store_id="store_b",
        store_name="Store B",
        source_title="iPhone 15",
        url="https://storeb.com/item",
        price=67000.0,
        final_price=67000.0,
        availability=Availability.IN_STOCK,
        specs=specs,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=now,
        affiliate_url=None,
    )
    scored_b = ScoredOffer(
        offer=offer_b,
        history=hist,
        fake_discount=fake_flag,
        confidence=conf,
        deal_score=88.0,
        verdict=DealVerdict.BUY,
        explanation="Great deal",
    )

    best = _pick_best_offer([scored_a, scored_b])
    # Must pick Offer B on merits, not monetization
    assert best.offer.store_id == "store_b"
    assert best.deal_score == 88.0


def test_same_product_cheaper_savings():
    """Assert cheapest_elsewhere_savings is computed when primary offer is not the cheapest."""
    from app.models import (
        NormalizedOffer, NormalizedSpecs, ScoredOffer, Availability,
        ExtractionMethod, VariantResult, HistoryStats, FakeDiscountFlag, ConfidenceBreakdown, DealVerdict
    )
    from app.orchestrator import _build_unified_products
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    specs = NormalizedSpecs(brand="Sony", model="WH-1000XM5")
    hist = HistoryStats(days_of_data=30, avg_30d=28000.0, low_90d=24990.0)
    fake_flag = FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=0.0, real_discount_vs_30d_pct=None)
    conf = ConfidenceBreakdown(freshness_weight=1.0, extraction_weight=1.0, match_weight=1.0, source_status_weight=1.0, overall=0.9)

    # Offer A: Current store price ₹29,990
    offer_a = NormalizedOffer(
        offer_id="offer_a_sony",
        store_id="store_a",
        store_name="Store A",
        source_title="Sony WH-1000XM5",
        url="https://storea.com/item",
        price=29990.0,
        final_price=29990.0,
        availability=Availability.IN_STOCK,
        specs=specs,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=now,
    )
    scored_a = ScoredOffer(
        offer=offer_a,
        history=hist,
        fake_discount=fake_flag,
        confidence=conf,
        deal_score=80.0,
        verdict=DealVerdict.BUY,
        explanation="Best verified offer",
    )

    # Offer B: Cheaper price ₹24,990 at Store B
    offer_b = NormalizedOffer(
        offer_id="offer_b_sony",
        store_id="store_b",
        store_name="Store B",
        source_title="Sony WH-1000XM5",
        url="https://storeb.com/item",
        price=24990.0,
        final_price=24990.0,
        availability=Availability.IN_STOCK,
        specs=specs,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=now,
    )
    scored_b = ScoredOffer(
        offer=offer_b,
        history=hist,
        fake_discount=fake_flag,
        confidence=conf,
        deal_score=75.0,
        verdict=DealVerdict.WAIT,
        explanation="Cheaper offer",
    )

    vr = VariantResult(
        variant_key="sony|wh1000xm5|none|none|black|none",
        canonical_title="Sony WH-1000XM5",
        specs=specs,
        best_offer=scored_a,
        all_offers=[scored_a, scored_b],
        total_offers=2,
        sources_checked=2,
    )

    items = _build_unified_products([vr])
    assert len(items) == 1
    prod = items[0]
    assert prod.price == 29990.0
    assert prod.best_price == 24990.0
    assert prod.cheapest_elsewhere_savings == 5000.0
    assert prod.cheapest_elsewhere_store == "Store B"
