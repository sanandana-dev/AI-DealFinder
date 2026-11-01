"""
Automated Test Suite for Fashion Category-Aware Search Routing System.

Tests:
1. Intent & Taxonomy Extraction for all 6 fashion queries:
   - "men's oversized black t-shirt under ₹800"
   - "women's ethnic kurti below 1500"
   - "men's sneakers below ₹3000"
   - "women's party dress under ₹2000"
   - "black hoodie for men maximum ₹1200"
   - "best jeans for college under ₹2000"
2. Normalization & Variant Key Integrity (gender, fit, style, size isolation).
3. Fashion Strategy Staged Routing Configuration (Tier 1 vs Tier 2).
4. Relevance vs Store Priority (Target match beats retailer bias).
5. Router Staged Execution (Early termination on >= 3 quality results, fallback on insufficient results or timeout).
6. Ask DealFinder Requirements Extraction for Fashion queries.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import List, Optional
import pytest
from app.query_parser import extract_requirements

from app.models import (
    Availability,
    ConfidenceBreakdown,
    DealVerdict,
    ExtractionMethod,
    FakeDiscountFlag,
    HistoryStats,
    NormalizedOffer,
    NormalizedSpecs,
    ParsedIntent,
    RawOffer,
    ScoredOffer,
    ScrapeResult,
    StoreStatus,
    VariantResult,
)
from app.normalize import normalize_offer_specs
from app.query_parser import parse_query
from app.taxonomy import ProductType
from app.search.router import SearchRouter
from app.search.strategies.fashion import FashionStrategy
from app.adapters.base import BaseStoreAdapter


def _make_raw_offer(
    store_id: str,
    title: str,
    price: float,
    url: Optional[str] = None,
) -> RawOffer:
    return RawOffer(
        store_id=store_id,
        store_name=store_id.title(),
        source_title=title,
        url=url or f"https://www.{store_id}.in/product/{abs(hash(title)) % 100000}",
        raw_price=price,
        final_price=price,
        mrp=price * 1.4,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=datetime.now(timezone.utc),
    )


def _make_norm_offer(
    store_id: str,
    title: str,
    price: float,
    gender: Optional[str] = None,
    product_type: Optional[str] = None,
    fit: Optional[str] = None,
    style: Optional[str] = None,
    color: Optional[str] = None,
    url: Optional[str] = None,
) -> NormalizedOffer:
    raw = _make_raw_offer(store_id, title, price, url)
    specs = normalize_offer_specs(raw)
    if gender:
        specs.gender = gender
    if product_type:
        specs.product_type = product_type
    if fit:
        specs.fashion_fit = fit
    if style:
        specs.fashion_style = style
    if color:
        specs.color = color

    return NormalizedOffer(
        offer_id=f"off-{abs(hash(title)) % 100000}",
        store_id=store_id,
        store_name=store_id.title(),
        url=raw.url,
        source_title=title,
        price=price,
        final_price=price,
        mrp=raw.mrp,
        availability=Availability.IN_STOCK,
        specs=specs,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=datetime.now(timezone.utc),
    )


def _make_variant_result(offer: NormalizedOffer) -> VariantResult:
    scored = ScoredOffer(
        offer=offer,
        history=HistoryStats(days_of_data=10),
        fake_discount=FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=15.0, real_discount_vs_30d_pct=None),
        confidence=ConfidenceBreakdown(freshness_weight=1.0, extraction_weight=1.0, match_weight=1.0, source_status_weight=1.0, overall=1.0),
        deal_score=85.0,
        verdict=DealVerdict.BUY,
        explanation="Verified deal",
    )
    return VariantResult(
        variant_key=offer.specs.variant_key(),
        canonical_title=offer.source_title,
        specs=offer.specs,
        best_offer=scored,
        all_offers=[scored],
        total_offers=1,
        sources_checked=1,
    )


class MockStoreAdapter(BaseStoreAdapter):
    """Mock adapter for verifying staged router behavior."""
    def __init__(
        self,
        name: str,
        offers: Optional[List[RawOffer]] = None,
        delay_sec: float = 0.0,
        should_fail: bool = False,
        should_timeout: bool = False,
    ):
        self.store_id = name
        self.store_name = name.title()
        self.mock_offers = offers or []
        self.delay_sec = delay_sec
        self.should_fail = should_fail
        self.should_timeout = should_timeout
        self.call_count = 0

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        self.call_count += 1
        if self.delay_sec > 0:
            await asyncio.sleep(self.delay_sec)
        if self.should_timeout:
            raise asyncio.TimeoutError(f"Simulated timeout for {self.store_name}")
        if self.should_fail:
            raise RuntimeError(f"Simulated scraper failure for {self.store_name}")

        return ScrapeResult(
            store_id=self.store_id,
            store_name=self.store_name,
            offers=self.mock_offers,
            status=StoreStatus.SUCCESS,
            search_query=query,
        )


# =========================================================================
# 1. PARSER & INTENT TESTS (Mandatory 6 test cases)
# =========================================================================

class TestFashionIntentParser:
    def test_query_1_mens_oversized_black_tshirt(self):
        q = "men's oversized black t-shirt under ₹800"
        intent = parse_query(q)
        assert intent.category == "fashion"
        assert intent.gender == "men"
        assert intent.requested_product_type == ProductType.T_SHIRT.value
        assert intent.fit == "oversized"
        assert intent.color == "black"
        assert intent.max_price == 800.0

    def test_query_2_womens_ethnic_kurti(self):
        q = "women's ethnic kurti below 1500"
        intent = parse_query(q)
        assert intent.category == "fashion"
        assert intent.gender == "women"
        assert intent.requested_product_type == ProductType.KURTI.value
        assert intent.style == "ethnic"
        assert intent.max_price == 1500.0

    def test_query_3_mens_sneakers(self):
        q = "men's sneakers below ₹3000"
        intent = parse_query(q)
        assert intent.category == "fashion"
        assert intent.gender == "men"
        assert intent.requested_product_type == ProductType.SNEAKERS.value
        assert intent.max_price == 3000.0

    def test_query_4_womens_party_dress(self):
        q = "women's party dress under ₹2000"
        intent = parse_query(q)
        assert intent.category == "fashion"
        assert intent.gender == "women"
        assert intent.requested_product_type == ProductType.DRESS.value
        assert intent.style == "party"
        assert intent.max_price == 2000.0

    def test_query_5_black_hoodie_for_men(self):
        q = "black hoodie for men maximum ₹1200"
        intent = parse_query(q)
        assert intent.category == "fashion"
        assert intent.gender == "men"
        assert intent.requested_product_type == ProductType.HOODIE.value
        assert intent.color == "black"
        assert intent.max_price == 1200.0

    def test_query_6_best_jeans_for_college(self):
        q = "best jeans for college under ₹2000"
        intent = parse_query(q)
        assert intent.category == "fashion"
        assert intent.requested_product_type == ProductType.JEANS.value
        assert intent.style == "college"
        assert intent.max_price == 2000.0


# =========================================================================
# 2. NORMALIZATION & VARIANT KEY TESTS
# =========================================================================

class TestFashionNormalization:
    def test_extracts_fashion_specs_from_title(self):
        raw = _make_raw_offer(
            "myntra",
            "Roadster Men Black Pure Cotton Oversized Casual T-shirt - Size XL",
            699.0,
        )
        specs = normalize_offer_specs(raw)
        assert specs.gender == "men"
        assert specs.color == "black"
        assert specs.fashion_fit == "oversized"
        assert specs.fashion_size == "XL"
        assert specs.product_type == ProductType.T_SHIRT.value

    def test_variant_keys_differ_for_different_genders_or_sizes(self):
        raw_m = _make_raw_offer("myntra", "Puma Unisex Black Sneakers Size UK 8", 2499.0)
        specs_m = normalize_offer_specs(raw_m)
        specs_m.brand = "Puma"
        specs_m.product_type = "sneakers"
        specs_m.gender = "men"
        specs_m.fashion_size = "UK 8"

        raw_w = _make_raw_offer("myntra", "Puma Unisex Black Sneakers Size UK 5", 2499.0)
        specs_w = normalize_offer_specs(raw_w)
        specs_w.brand = "Puma"
        specs_w.product_type = "sneakers"
        specs_w.gender = "women"
        specs_w.fashion_size = "UK 5"

        key_m = specs_m.variant_key()
        key_w = specs_w.variant_key()
        assert key_m != key_w, "Different gender or size must not collapse into same variant key"


# =========================================================================
# 3. FASHION STRATEGY CONFIGURATION & STORE TIERS
# =========================================================================

class TestFashionStrategyConfig:
    def test_tiers_and_thresholds(self):
        strategy = FashionStrategy()
        assert strategy.category_name == "Fashion"
        assert strategy.tier_1_stores == ["myntra", "ajio"]
        assert strategy.tier_2_stores == ["amazon", "flipkart", "meesho"]
        assert strategy.min_tier_1_quality_results == 3
        assert strategy.has_staged_search() is True


# =========================================================================
# 4. RELEVANCE VS STORE PRIORITY TEST
# =========================================================================

class TestFashionRelevanceRanking:
    def test_relevance_beats_store_priority(self):
        """
        Verify that a relevant item from a Tier 2 store (Amazon)
        outranks an irrelevant item from a Tier 1 store (Myntra).
        """
        strategy = FashionStrategy()
        intent = ParsedIntent(
            raw_query="men's oversized black t-shirt under 1000",
            category="fashion",
            gender="men",
            requested_product_type=ProductType.T_SHIRT.value,
            fit="oversized",
            color="black",
            max_price=1000.0,
        )

        # Tier 2 (Amazon): highly relevant men's oversized black t-shirt
        amazon_item = _make_norm_offer(
            store_id="amazon",
            title="Amazon Brand - Symbol Men's Oversized Fit Black T-Shirt",
            price=699.0,
            gender="men",
            product_type=ProductType.T_SHIRT.value,
            fit="oversized",
            color="black",
        )

        # Tier 1 (Myntra): irrelevant women's ethnic kurti
        myntra_item = _make_norm_offer(
            store_id="myntra",
            title="Anouk Women Black & Gold Ethnic Kurti",
            price=599.0,
            gender="women",
            product_type=ProductType.KURTI.value,
            fit="regular",
            color="black",
        )

        vr_amazon = _make_variant_result(amazon_item)
        vr_myntra = _make_variant_result(myntra_item)

        ranked = strategy.rank_results([vr_myntra, vr_amazon], intent)

        # Amazon men's item must be #1, beating Myntra's women's kurti
        assert ranked[0].best_offer.offer.store_id == "amazon"
        assert ranked[0].specs.gender == "men"
        assert ranked[1].best_offer.offer.store_id == "myntra"


# =========================================================================
# 5. SEARCH ROUTER STAGED SEARCH & FALLBACK TESTS
# =========================================================================

@pytest.mark.asyncio
class TestSearchRouterStagedExecution:
    async def test_staged_early_termination_when_tier_1_sufficient(self):
        """
        When Tier 1 (Myntra + AJIO) returns >= 3 quality results matching intent,
        Tier 2 adapters (Amazon, Flipkart, Meesho) must NOT be invoked.
        """
        # 3 matching items from Myntra & AJIO
        myntra_offers = [
            _make_raw_offer("myntra", "Roadster Men Black Oversized T-shirt A", 599.0),
            _make_raw_offer("myntra", "HRX Men Black Oversized T-shirt B", 649.0),
        ]
        ajio_offers = [
            _make_raw_offer("ajio", "Netplay Men Black Oversized T-shirt C", 549.0),
        ]
        amazon_offers = [
            _make_raw_offer("amazon", "Amazon Brand Men Black T-shirt D", 499.0),
        ]

        myntra_adapter = MockStoreAdapter("myntra", myntra_offers)
        ajio_adapter = MockStoreAdapter("ajio", ajio_offers)
        amazon_adapter = MockStoreAdapter("amazon", amazon_offers)
        flipkart_adapter = MockStoreAdapter("flipkart", [])
        meesho_adapter = MockStoreAdapter("meesho", [])

        router = SearchRouter(
            adapters=[myntra_adapter, ajio_adapter, amazon_adapter, flipkart_adapter, meesho_adapter]
        )

        query = "men's oversized black t-shirt under ₹800"
        response = await router.route_search(query, use_cache=False)

        # Tier 1 adapters must be called
        assert myntra_adapter.call_count == 1
        assert ajio_adapter.call_count == 1

        # Tier 2 adapters must NOT be called because Tier 1 met the quality threshold
        assert amazon_adapter.call_count == 0
        assert flipkart_adapter.call_count == 0
        assert meesho_adapter.call_count == 0

        total_matching_offers = sum(r.total_offers for r in response.results)
        assert total_matching_offers >= 3

    async def test_staged_fallback_to_tier_2_when_tier_1_insufficient(self):
        """
        When Tier 1 returns < 3 results, router continues and invokes Tier 2.
        """
        # Only 1 item from Myntra, 0 from AJIO
        myntra_offers = [
            _make_raw_offer("myntra", "Roadster Men Black Oversized T-shirt Single", 599.0),
        ]
        amazon_offers = [
            _make_raw_offer("amazon", "Amazon Men Black Oversized T-shirt", 699.0),
            _make_raw_offer("amazon", "Amazon Men Cotton Oversized Tee", 649.0),
        ]

        myntra_adapter = MockStoreAdapter("myntra", myntra_offers)
        ajio_adapter = MockStoreAdapter("ajio", [])
        amazon_adapter = MockStoreAdapter("amazon", amazon_offers)
        flipkart_adapter = MockStoreAdapter("flipkart", [])
        meesho_adapter = MockStoreAdapter("meesho", [])

        router = SearchRouter(
            adapters=[myntra_adapter, ajio_adapter, amazon_adapter, flipkart_adapter, meesho_adapter]
        )

        query = "men's oversized black t-shirt under ₹800"
        response = await router.route_search(query, use_cache=False)

        # Both Tier 1 and Tier 2 should have been queried
        assert myntra_adapter.call_count == 1
        assert ajio_adapter.call_count == 1
        assert amazon_adapter.call_count == 1

        # Total results must combine both tiers
        stores_present = {r.best_offer.offer.store_id.lower() for r in response.results}
        assert "myntra" in stores_present
        assert "amazon" in stores_present

    async def test_staged_fallback_when_tier_1_times_out(self):
        """
        When Tier 1 stores timeout or fail, the search must not fail;
        it should seamlessly query Tier 2.
        """
        myntra_adapter = MockStoreAdapter("myntra", should_timeout=True)
        ajio_adapter = MockStoreAdapter("ajio", should_fail=True)
        amazon_offers = [
            _make_raw_offer("amazon", "Allen Solly Men Black Oversized T-shirt", 749.0),
        ]
        amazon_adapter = MockStoreAdapter("amazon", amazon_offers)

        router = SearchRouter(
            adapters=[myntra_adapter, ajio_adapter, amazon_adapter]
        )

        query = "men's oversized black t-shirt under ₹800"
        response = await router.route_search(query, use_cache=False)

        # Amazon was called and returned results
        assert amazon_adapter.call_count == 1
        assert len(response.results) == 1
        assert response.results[0].best_offer.offer.store_id.lower() == "amazon"

    async def test_deduplication_across_tiers(self):
        """
        Duplicate URLs or identical offers across tiers must be deduplicated.
        """
        dup_url = "https://www.highlander.in/unique-tshirt-123"
        myntra_offers = [_make_raw_offer("myntra", "Highlander Men Black Oversized T-shirt", 499.0, url=dup_url)]
        amazon_offers = [_make_raw_offer("amazon", "Highlander Men Black Oversized T-shirt", 499.0, url=dup_url)]

        myntra_adapter = MockStoreAdapter("myntra", myntra_offers)
        amazon_adapter = MockStoreAdapter("amazon", amazon_offers)

        router = SearchRouter(adapters=[myntra_adapter, amazon_adapter])
        query = "men's oversized black t-shirt under ₹800"
        response = await router.route_search(query, use_cache=False)

        # Deduplication ensures we don't have duplicate results
        vkeys = [r.variant_key for r in response.results]
        assert len(vkeys) == len(set(vkeys))


# =========================================================================
# 6. ASK DEALFINDER EXTRACTOR TESTS
# =========================================================================

class TestAskDealfinderFashionExtractor:
    def test_extract_requirements_fashion(self):
        req = extract_requirements("men's oversized black t-shirt under ₹800")
        assert str(req.category).lower() == "fashion"
        assert req.product_type in ("t_shirt", "t-shirt")
        assert req.gender == "men"
        assert req.fit == "oversized"
        assert req.color == "black"
        assert req.budget_max == 800.0
        assert "oversized" in req.clean_search_query
        assert "t-shirt" in req.clean_search_query or "t shirt" in req.clean_search_query
