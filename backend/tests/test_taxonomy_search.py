"""
Comprehensive Test Suite for Category Taxonomy, Intent Classification,
Single-Flight Coalescing, Cache, and Search Strategy Routing.
"""
import asyncio
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import db
from app.common.taxonomy import TAXONOMY, get_taxonomy, get_category, detect_category_from_text
from app.search.intent import QueryIntentType, classify_intent
from app.search.single_flight import SingleFlight
from app.search.cache import SearchCache
from app.search.strategies import (
    STRATEGY_REGISTRY,
    get_strategy_for_category,
    FashionStrategy,
    ElectronicsStrategy,
    GamingStrategy,
)


@pytest.fixture
def client():
    return TestClient(app)


# ===========================================================================
# 1. Taxonomy Structure & Lookup Tests
# ===========================================================================

def test_taxonomy_structure():
    tax = get_taxonomy()
    expected_categories = [
        "electronics",
        "fashion",
        "home-living",
        "gaming",
        "beauty",
        "automotive",
        "sports-fitness",
        "books-stationery",
    ]
    for cat in expected_categories:
        assert cat in tax, f"Missing category: {cat}"
        cat_info = tax[cat]
        assert "name" in cat_info
        assert "slug" in cat_info
        assert "subcategories" in cat_info
        assert len(cat_info["subcategories"]) >= 3
        assert "stores" in cat_info
        assert "attributes" in cat_info


def test_category_lookup():
    cat = get_category("electronics")
    assert cat is not None
    assert cat["name"] == "Electronics"
    assert "mobiles" in [s["slug"] for s in cat["subcategories"]]

    missing = get_category("non_existent_category")
    assert missing is None


def test_detect_category_from_text():
    assert detect_category_from_text("running shoes for men") == "fashion" or detect_category_from_text("running shoes for men") == "sports-fitness"
    assert detect_category_from_text("oversized hoodie") == "fashion"
    assert detect_category_from_text("gaming laptop RTX 4060") == "gaming" or detect_category_from_text("gaming laptop RTX 4060") == "electronics"
    assert detect_category_from_text("refrigerator and microwave") == "home-living"
    assert detect_category_from_text("lipstick and sunscreen serum") == "beauty"


# ===========================================================================
# 2. Intent Classifier Tests
# ===========================================================================

def test_intent_exact_product_model():
    intent = classify_intent("iPhone 16 128GB")
    assert intent.intent_type == QueryIntentType.EXACT_PRODUCT
    assert intent.primary_category == "electronics"
    assert intent.detected_specs.get("storage") == "128GB"


def test_intent_exact_product_sku():
    intent = classify_intent("Sony WH-1000XM5 headphones")
    assert intent.intent_type == QueryIntentType.EXACT_PRODUCT
    assert intent.primary_category == "electronics"


def test_intent_exact_product_url():
    url = "https://www.amazon.in/Apple-iPhone-16-128-GB/dp/B0DGJ9N27C"
    intent = classify_intent(url)
    assert intent.intent_type == QueryIntentType.EXACT_PRODUCT
    assert intent.asin_or_sku == "B0DGJ9N27C"
    assert intent.retailer_url == url


def test_intent_discovery_budget():
    intent = classify_intent("best gaming laptop under 75000")
    assert intent.intent_type == QueryIntentType.DISCOVERY
    assert intent.max_price == 75000.0


def test_intent_discovery_fashion():
    intent = classify_intent("black oversized hoodie for men")
    assert intent.intent_type == QueryIntentType.DISCOVERY
    assert intent.primary_category == "fashion"
    assert intent.detected_specs.get("color") == "Black"


# ===========================================================================
# 3. Strategy Store Routing & Isolation Tests
# ===========================================================================

def test_fashion_strategy_store_isolation():
    fashion = get_strategy_for_category("fashion")
    assert isinstance(fashion, FashionStrategy)
    allowed = [s.lower() for s in fashion.allowed_stores]

    # Must contain fashion stores
    assert "amazon" in allowed
    assert "flipkart" in allowed
    assert "tatacliq" in allowed
    assert "snapdeal" in allowed

    # Must NOT route to electronics stores
    assert "croma" not in allowed
    assert "reliancedigital" not in allowed


def test_electronics_strategy_stores():
    elec = get_strategy_for_category("electronics")
    assert isinstance(elec, ElectronicsStrategy)
    allowed = [s.lower() for s in elec.allowed_stores]
    assert "amazon" in allowed
    assert "flipkart" in allowed
    assert "croma" in allowed
    assert "reliancedigital" in allowed


# ===========================================================================
# 4. Single-Flight Coalescing Tests
# ===========================================================================

@pytest.mark.asyncio
async def test_single_flight_coalescing():
    sf = SingleFlight()
    execution_counter = 0

    async def mock_expensive_search(q: str):
        nonlocal execution_counter
        execution_counter += 1
        await asyncio.sleep(0.05)
        return {"query": q, "status": "ok"}

    # Launch 5 concurrent identical queries
    results = await asyncio.gather(
        sf.execute("rtx 4060", mock_expensive_search, "rtx 4060"),
        sf.execute("rtx 4060", mock_expensive_search, "rtx 4060"),
        sf.execute("rtx 4060", mock_expensive_search, "rtx 4060"),
        sf.execute("rtx 4060", mock_expensive_search, "rtx 4060"),
        sf.execute("rtx 4060", mock_expensive_search, "rtx 4060"),
    )

    assert len(results) == 5
    for r in results:
        assert r == {"query": "rtx 4060", "status": "ok"}

    # Exactly 1 underlying search task should have executed
    assert execution_counter == 1


# ===========================================================================
# 5. Search LRU Cache Tests
# ===========================================================================

@pytest.mark.asyncio
async def test_search_cache_ttl_and_hit():
    cache = SearchCache(maxsize=3, default_ttl_seconds=1)
    k1 = cache.build_key("laptop", "electronics")

    await cache.set(k1, {"data": "hit"})
    val = await cache.get(k1)
    assert val == {"data": "hit"}

    # Test expiration
    await asyncio.sleep(1.05)
    expired = await cache.get(k1)
    assert expired is None


# ===========================================================================
# 6. API Endpoints Tests
# ===========================================================================

def test_categories_api(client):
    res = client.get("/api/v1/categories")
    assert res.status_code == 200
    data = res.json()
    assert "categories" in data
    assert "primary_categories" in data
    assert len(data["primary_categories"]) == 8
    assert data["total"] >= 8

    # Alias /api/categories
    alias_res = client.get("/api/categories")
    assert alias_res.status_code == 200
    assert len(alias_res.json()["primary_categories"]) == 8


def test_category_detail_api(client):
    res = client.get("/api/v1/categories/fashion")
    assert res.status_code == 200
    data = res.json()
    assert data["name"] == "Fashion"
    assert "subcategories" in data
    assert len(data["subcategories"]) >= 5

    res_404 = client.get("/api/v1/categories/unknown-category")
    assert res_404.status_code == 404


def test_database_schema_migration():
    conn = db.get_conn()
    try:
        cur_prod = conn.execute("PRAGMA table_info(products)")
        prod_cols = {row["name"] for row in cur_prod.fetchall()}
        assert "primary_category" in prod_cols
        assert "subcategory" in prod_cols

        cur_deals = conn.execute("PRAGMA table_info(deals)")
        deals_cols = {row["name"] for row in cur_deals.fetchall()}
        assert "primary_category" in deals_cols
        assert "subcategory" in deals_cols

        # Verify view
        cur_view = conn.execute("SELECT name FROM sqlite_master WHERE type='view' AND name='canonical_products'")
        assert cur_view.fetchone() is not None
    finally:
        conn.close()


def test_base_strategy_rank_results_defensive():
    """Verify base strategy ranking handles missing verified_discount_pct or partial offers cleanly."""
    from app.search.strategies.base import BaseCategoryStrategy
    from app.search.intent import QueryIntent, QueryIntentType
    from app.models import VariantResult, ScoredOffer, NormalizedOffer, NormalizedSpecs, Availability, ExtractionMethod, HistoryStats, FakeDiscountFlag, ConfidenceBreakdown, DealVerdict
    from datetime import datetime, timezone

    strategy = BaseCategoryStrategy()
    intent = QueryIntent(raw_query="test", normalized_query="test", intent_type=QueryIntentType.DISCOVERY)

    specs = NormalizedSpecs(brand="Test", model="ModelX")
    offer = NormalizedOffer(
        offer_id="1",
        store_id="store_a",
        store_name="Store A",
        url="https://example.com/1",
        source_title="Test Product",
        price=1000.0,
        final_price=1000.0,
        availability=Availability.IN_STOCK,
        specs=specs,
        extraction_method=ExtractionMethod.CSS_SELECTOR,
        checked_at=datetime.now(timezone.utc),
        # verified_discount_pct and discount_pct default to 0.0
    )
    scored = ScoredOffer(
        offer=offer,
        history=HistoryStats(days_of_data=10),
        fake_discount=FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=15.0, real_discount_vs_30d_pct=None),
        confidence=ConfidenceBreakdown(freshness_weight=1.0, extraction_weight=1.0, match_weight=1.0, source_status_weight=1.0, overall=1.0),
        deal_score=85.0,
        verdict=DealVerdict.BUY,
        explanation="Great deal",
    )
    vr = VariantResult(
        variant_key="test|modelx",
        canonical_title="Test Product",
        specs=specs,
        best_offer=scored,
        all_offers=[scored],
        total_offers=1,
        sources_checked=1,
    )

    ranked = strategy.rank_results([vr], intent)
    assert len(ranked) == 1
    assert ranked[0].variant_key == "test|modelx"

