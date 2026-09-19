import pytest
from datetime import datetime, timezone

from app import db
from app.adapters.base import BaseStoreAdapter
from app.models import (
    Availability,
    ExtractionMethod,
    RawOffer,
    ScrapeResult,
    StoreStatus,
)
from app.orchestrator import run_search


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    yield


class SuccessAdapter(BaseStoreAdapter):
    store_id = "working_store"
    store_name = "Working Store"

    async def search(self, query: str, max_results: int = 20) -> ScrapeResult:
        offer = RawOffer(
            store_id=self.store_id,
            store_name=self.store_name,
            source_title="Apple iPhone 16 128GB Black",
            url="https://workingstore.com/p/iphone16",
            raw_price=74999.0,
            mrp=79900.0,
            availability=Availability.IN_STOCK,
            brand="Apple",
            model="iPhone 16",
            raw_specs={"storage": "128GB", "color": "Black"},
            extraction_method=ExtractionMethod.STRUCTURED_DATA,
            checked_at=datetime.now(timezone.utc),
        )
        return ScrapeResult(
            store_id=self.store_id,
            status=StoreStatus.SUCCESS,
            offers=[offer],
            response_time_ms=100,
        )


class BlockedAdapter(BaseStoreAdapter):
    store_id = "blocked_store"
    store_name = "Blocked Store"

    async def search(self, query: str, max_results: int = 20) -> ScrapeResult:
        return ScrapeResult(
            store_id=self.store_id,
            status=StoreStatus.BLOCKED,
            offers=[],
            error_message="HTTP 503 Bot Block",
            response_time_ms=250,
        )


class CaptchaAdapter(BaseStoreAdapter):
    store_id = "captcha_store"
    store_name = "Captcha Store"

    async def search(self, query: str, max_results: int = 20) -> ScrapeResult:
        return ScrapeResult(
            store_id=self.store_id,
            status=StoreStatus.CAPTCHA,
            offers=[],
            error_message="CAPTCHA challenge encountered",
            response_time_ms=200,
        )


@pytest.mark.asyncio
async def test_mixed_adapter_failure_isolation():
    adapters = [SuccessAdapter(), BlockedAdapter(), CaptchaAdapter()]

    response = await run_search("iphone 16", adapters=adapters, use_cache=False)

    # 1. Pipeline checked all 3 adapters concurrently
    assert response.sources_checked == 3
    # 2. Exactly 1 succeeded
    assert response.sources_successful == 1

    # 3. Failures are documented in source_errors without crashing the request
    errors_str = " ".join(response.source_errors)
    assert "blocked_store" in errors_str
    assert "captcha_store" in errors_str

    # 4. Results from the working adapter are preserved and ranked
    assert response.total_matches == 1
    assert len(response.results) == 1
    best_offer = response.results[0].best_offer.offer
    assert best_offer.store_id == "working_store"
    assert best_offer.final_price == 74999.0
