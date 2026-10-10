import asyncio
from datetime import datetime, timezone
import pytest
from app.config import settings
from app.models import Availability, NormalizedOffer, NormalizedSpecs, ParsedIntent, RawOffer, ScrapeResult, StoreStatus
from app.adapters.base import BaseStoreAdapter
from app.orchestrator import run_search, _apply_intent_filters
from app.services import circuit_breaker


class FailingAdapter(BaseStoreAdapter):
    def __init__(self, store_id="fail_store", error_type="exception"):
        self.store_id = store_id
        self.store_name = "Fail Store"
        self.error_type = error_type

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        if self.error_type == "timeout":
            await asyncio.sleep(2.0)
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=[])
        elif self.error_type == "rate_limit":
            raise Exception("HTTP 429 Rate limit exceeded")
        else:
            raise ValueError("Unexpected scraper parsing failure")


class GoodAdapter(BaseStoreAdapter):
    def __init__(self, store_id="good_store"):
        self.store_id = store_id
        self.store_name = "Good Store"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        return ScrapeResult(
            store_id=self.store_id,
            store_name=self.store_name,
            status=StoreStatus.SUCCESS,
            offers=[
                RawOffer(
                    store_id=self.store_id,
                    store_name=self.store_name,
                    source_title=f"Good Laptop {query}",
                    url="https://croma.com/p/good123",
                    raw_price=45000.0,
                    mrp=55000.0,
                    availability=Availability.IN_STOCK,
                )
            ],
        )


@pytest.mark.asyncio
async def test_adapter_timeout_and_exception_isolation(monkeypatch, tmp_path):
    from app import db
    test_db = str(tmp_path / "test_iso.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()

    # Set timeout low
    monkeypatch.setattr(settings, "adapter_timeout_seconds", 0.05)
    monkeypatch.setattr(settings, "interactive_scraper_timeout_seconds", 0.05)

    adapters = [
        FailingAdapter(store_id="timeout_store", error_type="timeout"),
        FailingAdapter(store_id="rate_store", error_type="rate_limit"),
        FailingAdapter(store_id="crash_store", error_type="exception"),
        GoodAdapter(store_id="good_store"),
    ]

    res = await run_search("laptop", adapters, use_cache=False)
    assert res is not None
    # Good store results are not taken down by failing stores
    assert res.total_matches >= 1
    # Check that error stores were recorded in source_errors
    assert any("rate limited" in err.lower() or "parser error" in err.lower() or "timed out" in err.lower() for err in res.source_errors)


def test_spec_hard_filter_drops_mismatch_and_keeps_unknown():
    intent = ParsedIntent(
        raw_query="laptop 16gb ram 512gb ssd",
        required_specs={"ram": "16GB", "storage": "512GB", "gpu": "RTX 4060"},
    )

    now = datetime.now(timezone.utc)
    # Offer 1: Exact match on known specs
    o1 = NormalizedOffer(
        offer_id="s1:1",
        store_id="croma",
        store_name="Croma",
        url="https://croma.com/p/1",
        source_title="Laptop 1",
        price=60000.0,
        final_price=60000.0,
        availability=Availability.IN_STOCK,
        specs=NormalizedSpecs(ram="16GB", storage="512GB", gpu="RTX 4060"),
        extraction_method="css_selector",
        checked_at=now,
    )

    # Offer 2: RAM mismatch (8GB instead of 16GB) -> must be hard-dropped
    o2 = NormalizedOffer(
        offer_id="s1:2",
        store_id="croma",
        store_name="Croma",
        url="https://croma.com/p/2",
        source_title="Laptop 2",
        price=55000.0,
        final_price=55000.0,
        availability=Availability.IN_STOCK,
        specs=NormalizedSpecs(ram="8GB", storage="512GB", gpu="RTX 4060"),
        extraction_method="css_selector",
        checked_at=now,
    )

    # Offer 3: Unknown RAM and GPU (None), but matching storage -> unknown values stay
    o3 = NormalizedOffer(
        offer_id="s1:3",
        store_id="croma",
        store_name="Croma",
        url="https://croma.com/p/3",
        source_title="Laptop 3",
        price=58000.0,
        final_price=58000.0,
        availability=Availability.IN_STOCK,
        specs=NormalizedSpecs(ram=None, storage="512GB", gpu=None),
        extraction_method="css_selector",
        checked_at=now,
    )

    filtered = _apply_intent_filters([o1, o2, o3], intent)
    ids = [o.offer_id for o in filtered]
    assert "s1:1" in ids
    assert "s1:2" not in ids
    assert "s1:3" in ids


@pytest.mark.asyncio
async def test_circuit_breaker_paused_adapter_skipped_with_warning(monkeypatch, tmp_path):
    from app import db
    test_db = str(tmp_path / "test_cb2.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()

    monkeypatch.setattr(circuit_breaker, "is_adapter_available", lambda sid: sid != "paused_store")

    adapters = [
        GoodAdapter(store_id="paused_store"),
        GoodAdapter(store_id="live_store"),
    ]

    res = await run_search("laptop", adapters, use_cache=False)
    assert any("paused by circuit breaker" in w.lower() for w in res.warnings)
