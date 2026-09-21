import pytest
from app.adapters.scrapers.base_scraper import ScrapeCachePolicy, get_current_cache_policy
from app.config import settings
from app.orchestrator import run_search
from app.adapters.base import BaseStoreAdapter
from app.models import ScrapeResult, StoreStatus, RawOffer
from app import db


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_cache.db")
    db.init_db()
    yield


def test_cache_policy_context():
    """Verify ScrapeCachePolicy sets appropriate TTL context."""
    assert get_current_cache_policy() == "interactive"

    with ScrapeCachePolicy("scheduled"):
        assert get_current_cache_policy() == "scheduled"

    assert get_current_cache_policy() == "interactive"


@pytest.mark.asyncio
async def test_stale_cache_prevention_on_scheduled_scan():
    """Verify that background scans (use_cache=False) do not return stale cache."""
    call_count = 0

    class CountingAdapter(BaseStoreAdapter):
        store_id = "test_store"
        store_name = "Test Store"

        async def search(self, query: str) -> ScrapeResult:
            nonlocal call_count
            call_count += 1
            return ScrapeResult(
                store_id=self.store_id,
                store_name=self.store_name,
                status=StoreStatus.SUCCESS,
                offers=[
                    RawOffer(
                        store_id=self.store_id,
                        store_name=self.store_name,
                        url="https://example.com/item1",
                        source_title=f"Sample Product Call {call_count}",
                        raw_price=1000.0 * call_count,
                    )
                ],
            )

    adapter = CountingAdapter()

    # 1. Interactive search with cache
    resp1 = await run_search("sample item", [adapter], use_cache=True)
    assert call_count == 1
    assert resp1.products[0].price == 1000.0

    # 2. Scheduled search with use_cache=False must NOT use cached result
    with ScrapeCachePolicy("scheduled"):
        resp2 = await run_search("sample item", [adapter], use_cache=False)
        assert call_count == 2
        assert resp2.products[0].price == 2000.0
