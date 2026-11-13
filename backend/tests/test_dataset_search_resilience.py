from pathlib import Path
import pytest
import asyncio
from app import db as db_module
from app.adapters.base import BaseStoreAdapter
from app.models import ScrapeResult, StoreStatus, RawOffer
from app.search.router import SearchRouter
from app.services.dataset_search import dataset_search_service

@pytest.fixture(autouse=True)
def use_real_dealfinder_db(monkeypatch):
    real_db = Path(__file__).resolve().parent.parent / "app" / "dealfinder.db"
    if real_db.exists():
        monkeypatch.setattr(db_module, "DB_PATH", real_db)
    yield

class MockFailingStoreAdapter(BaseStoreAdapter):
    def __init__(self, name: str):
        self.store_id = name
        self.store_name = name

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        return ScrapeResult(
            store_id=self.store_id,
            status=StoreStatus.RATE_LIMITED,
            offers=[],
            error_message="HTTP 429 Too Many Requests: Store Rate Limited",
        )

    def parse_page(self, html: str, url: str):
        return []

    def normalize(self, raw: RawOffer):
        return None


@pytest.mark.asyncio
async def test_dataset_first_search_all_10_queries():
    """Verify that all 10 target queries successfully return verified products from dataset."""
    target_queries = [
        "Bluetooth keyboard",
        "Wireless mouse",
        "Gaming laptop",
        "iPhone",
        "Samsung smartphone",
        "Headphones",
        "Mechanical keyboard",
        "Smartwatch",
        "Monitor",
        "SSD",
    ]

    for q in target_queries:
        res = dataset_search_service.search(q)
        assert res["total_matches"] > 0, f"Query '{q}' should have matched products in dataset"
        assert len(res["products"]) > 0, f"Query '{q}' should have returned non-empty products list"
        top_prod = res["products"][0]
        assert top_prod.title, f"Top product for '{q}' must have a title"
        assert top_prod.price > 0, f"Top product for '{q}' must have a recorded price"
        assert top_prod.source == "dataset", f"Top product source should be 'dataset'"


@pytest.mark.asyncio
async def test_search_router_resilience_when_all_retailers_rate_limited():
    """Verify that when external store scrapers are rate-limited, router returns dataset products."""
    router = SearchRouter(adapters=[
        MockFailingStoreAdapter("amazon_in"),
        MockFailingStoreAdapter("flipkart"),
        MockFailingStoreAdapter("croma"),
    ])

    resp = await router.route_and_search("Bluetooth keyboard", use_cache=False)
    assert resp.status in ("partial", "success")
    assert resp.status != "all_failed", "Must never return all_failed when dataset products match"
    assert resp.total_matches > 0, "Must return matches from dataset"
    assert len(resp.products) > 0, "Products list must not be empty"
    assert resp.stores_compared > 0, "Stores compared must be positive"
    assert any("rate-limited" in w.lower() or "catalog" in w.lower() for w in resp.warnings)


@pytest.mark.asyncio
async def test_iphone_accessory_filtering():
    """Verify that searching for iPhone returns actual iPhones rather than phone cases."""
    res = dataset_search_service.search("iPhone")
    assert res["total_matches"] > 0
    top_titles = [p.title.lower() for p in res["products"][:5]]
    # Ensure top results are genuine iPhones, not screen guards or cases
    assert any("iphone 15" in t or "iphone 16" in t for t in top_titles)
    for t in top_titles[:3]:
        assert "case" not in t
        assert "tempe" not in t
        assert "glass" not in t


@pytest.mark.asyncio
async def test_samsung_smartphone_relevance():
    """Verify that searching for Samsung smartphone returns phones, not monitors."""
    res = dataset_search_service.search("Samsung smartphone")
    assert res["total_matches"] > 0
    top = res["products"][0]
    assert "samsung" in top.title.lower()
    assert any(term in top.title.lower() for term in ["5g", "mobile", "phone", "galaxy", "smartphone"])
    assert "monitor" not in top.title.lower()
