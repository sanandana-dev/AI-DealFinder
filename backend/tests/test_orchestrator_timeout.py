import asyncio
import logging
import pytest
from app.orchestrator import run_search
from app.adapters.base import BaseStoreAdapter
from app.models import RawOffer, ScrapeResult, StoreStatus
from app.config import settings


class TimeoutAdapter(BaseStoreAdapter):
    def __init__(self):
        self.store_id = "test_timeout_store"
        self.store_name = "Timeout Test Store"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        await asyncio.sleep(5.0)
        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=[])


class FastAdapter(BaseStoreAdapter):
    def __init__(self):
        self.store_id = "test_fast_store"
        self.store_name = "Fast Test Store"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        return ScrapeResult(
            store_id=self.store_id,
            store_name=self.store_name,
            status=StoreStatus.SUCCESS,
            offers=[
                RawOffer(
                    store_id=self.store_id,
                    store_name=self.store_name,
                    source_title=f"Fast Product {query}",
                    url="https://croma.com/p/fast123",
                    raw_price=1999.0,
                    mrp=2999.0,
                )
            ],
        )


@pytest.mark.asyncio
async def test_orchestrator_adapter_timeout_isolation_and_logger(monkeypatch, caplog):
    monkeypatch.setattr(settings, "interactive_scraper_timeout_seconds", 0.1)

    with caplog.at_level(logging.WARNING, logger="dealfinder.orchestrator"):
        resp = await run_search("running shoes", [TimeoutAdapter(), FastAdapter()], use_cache=False)

    assert resp is not None
    # Fast adapter succeeded
    assert resp.total_matches >= 1
    # Verify timeout log was generated without NameError on logger
    assert any("timed out after" in record.message for record in caplog.records)
