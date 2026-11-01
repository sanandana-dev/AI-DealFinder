"""
Unit tests for Search Engine Orchestration, Circuit Breakers, and Query Processing.
Uses mocked providers to deterministically test all failure, recovery, concurrency,
and normalization modes without external network dependencies.
"""
import asyncio
import pytest
from datetime import datetime, timedelta, timezone
from typing import List

from app.adapters.base import BaseStoreAdapter
from app.models import (
    Availability,
    ExtractionMethod,
    RawOffer,
    ScrapeResult,
    StoreStatus,
    ParsedIntent,
)
from app.orchestrator import run_search
from app.services import circuit_breaker
from app import db
from app.query_parser import parse_query
from app.adapters.scrapers.price_utils import parse_price


class MockStoreAdapter(BaseStoreAdapter):
    def __init__(
        self,
        store_id: str,
        store_name: str,
        status: StoreStatus = StoreStatus.SUCCESS,
        offers: List[RawOffer] = None,
        delay_s: float = 0.0,
        should_raise: bool = False,
    ):
        self.store_id = store_id
        self.store_name = store_name
        self.status = status
        self.offers = offers or []
        self.delay_s = delay_s
        self.should_raise = should_raise
        self.call_count = 0

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        self.call_count += 1
        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)
        if self.should_raise:
            raise ConnectionError(f"Simulated network connection dropped for {self.store_id}")
        return ScrapeResult(
            store_id=self.store_id,
            store_name=self.store_name,
            status=self.status,
            offers=self.offers,
            error_message="Simulated failure" if self.status not in (StoreStatus.SUCCESS, StoreStatus.NO_RESULTS) else None,
        )


def _make_raw_offer(store_id: str, title: str, price: float, url: str) -> RawOffer:
    return RawOffer(
        store_id=store_id,
        store_name=store_id.title(),
        source_title=title,
        url=url,
        raw_price=price,
        mrp=price * 1.3,
        currency="INR",
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.CSS_SELECTOR,
    )


@pytest.fixture(autouse=True)
def clean_cb_state():
    """Ensure circuit breaker test stores start unpaused."""
    for s in ["mock_a", "mock_b", "mock_c", "mock_timeout"]:
        circuit_breaker.unpause_adapter(s)
    yield
    for s in ["mock_a", "mock_b", "mock_c", "mock_timeout"]:
        circuit_breaker.unpause_adapter(s)


@pytest.mark.asyncio
async def test_search_all_providers_succeed():
    """1. Search completed with results when all providers succeed."""
    offer_a = _make_raw_offer("mock_a", "Portronics Bubble Wireless Keyboard", 899.0, "https://mocka.com/item1")
    offer_b = _make_raw_offer("mock_b", "Portronics Bubble Wireless Keyboard", 949.0, "https://mockb.com/item1")

    adapters = [
        MockStoreAdapter("mock_a", "Mock A", StoreStatus.SUCCESS, [offer_a]),
        MockStoreAdapter("mock_b", "Mock B", StoreStatus.SUCCESS, [offer_b]),
    ]

    resp = await run_search("portronics bluetooth keyboard", adapters, use_cache=False)
    assert resp.status == "success"
    assert resp.total_matches > 0
    assert resp.sources_successful == 2
    assert resp.sources_checked == 2
    assert resp.best_price == 899.0
    assert len(resp.source_errors) == 0


@pytest.mark.asyncio
async def test_search_no_products_found():
    """2. Search completed but no products were found across healthy providers."""
    adapters = [
        MockStoreAdapter("mock_a", "Mock A", StoreStatus.NO_RESULTS, []),
        MockStoreAdapter("mock_b", "Mock B", StoreStatus.NO_RESULTS, []),
    ]

    resp = await run_search("nonexistent item 999 xyz", adapters, use_cache=False)
    assert resp.status == "no_results"
    assert resp.total_matches == 0
    assert resp.sources_successful == 2
    assert resp.sources_checked == 2


@pytest.mark.asyncio
async def test_search_one_provider_failing_partial():
    """3. Partial search: one provider fails, another succeeds with valid products."""
    offer_a = _make_raw_offer("mock_a", "Logitech K380 Bluetooth Keyboard", 2495.0, "https://mocka.com/logi")

    adapters = [
        MockStoreAdapter("mock_a", "Mock A", StoreStatus.SUCCESS, [offer_a]),
        MockStoreAdapter("mock_b", "Mock B", StoreStatus.BLOCKED, []),
    ]

    resp = await run_search("bluetooth keyboard", adapters, use_cache=False)
    assert resp.status == "partial"
    assert resp.total_matches > 0
    assert resp.sources_successful == 1
    assert resp.sources_checked == 2
    assert len(resp.source_errors) == 1
    assert "Mock B" in resp.source_errors[0] or "mock_b" in resp.source_errors[0]
    # Healthy provider's results must be preserved
    assert resp.products[0].price == 2495.0


@pytest.mark.asyncio
async def test_search_multiple_providers_failing_partial():
    """4. Multiple providers fail, but surviving provider still returns results."""
    offer_a = _make_raw_offer("mock_a", "Portronics Toad Wireless Mouse", 499.0, "https://mocka.com/mouse")

    adapters = [
        MockStoreAdapter("mock_a", "Mock A", StoreStatus.SUCCESS, [offer_a]),
        MockStoreAdapter("mock_b", "Mock B", StoreStatus.BLOCKED, []),
        MockStoreAdapter("mock_c", "Mock C", StoreStatus.RATE_LIMITED, []),
    ]

    resp = await run_search("wireless mouse", adapters, use_cache=False)
    assert resp.status == "partial"
    assert resp.total_matches > 0
    assert resp.sources_successful == 1
    assert resp.sources_checked == 3
    assert len(resp.source_errors) == 2


@pytest.mark.asyncio
async def test_search_all_providers_failing():
    """5. All providers fail (status == 'all_failed')."""
    adapters = [
        MockStoreAdapter("mock_a", "Mock A", StoreStatus.BLOCKED, []),
        MockStoreAdapter("mock_b", "Mock B", should_raise=True),
    ]

    resp = await run_search("bluetooth keyboard", adapters, use_cache=False)
    assert resp.status == "all_failed"
    assert resp.total_matches == 0
    assert resp.sources_successful == 0
    assert resp.sources_checked == 2
    assert len(resp.source_errors) == 2


@pytest.mark.asyncio
async def test_search_provider_timeout_isolation(monkeypatch):
    """6. Provider timeout is safely caught and isolated without breaking search."""
    from app.config import settings
    monkeypatch.setattr(settings, "adapter_timeout_seconds", 0.2)
    monkeypatch.setattr(settings, "interactive_scraper_timeout_seconds", 0.2)

    offer_a = _make_raw_offer("mock_a", "Portronics Keyboard", 799.0, "https://mocka.com/fast")
    fast_adapter = MockStoreAdapter("mock_a", "Mock A", StoreStatus.SUCCESS, [offer_a], delay_s=0.01)
    slow_adapter = MockStoreAdapter("mock_timeout", "Slow Store", StoreStatus.SUCCESS, [], delay_s=1.0)

    resp = await run_search("bluetooth keyboard", [fast_adapter, slow_adapter], use_cache=False)
    assert resp.status == "partial"
    assert resp.total_matches == 1
    assert resp.sources_successful == 1
    assert any("timed out" in err.lower() for err in resp.source_errors)


@pytest.mark.asyncio
async def test_circuit_breaker_activation_and_recovery():
    """7. Circuit breaker activates after threshold failures and recovers via half-open probe."""
    store_id = "mock_a"
    circuit_breaker.unpause_adapter(store_id)
    assert circuit_breaker.get_circuit_state(store_id) == "CLOSED"

    # Record 3 failures -> Should trip circuit breaker to OPEN
    circuit_breaker.record_adapter_result(store_id, False, latency_ms=100.0, error_message="503 Service Unavailable")
    assert circuit_breaker.get_circuit_state(store_id) == "CLOSED"
    circuit_breaker.record_adapter_result(store_id, False, latency_ms=100.0, error_message="503 Service Unavailable")
    assert circuit_breaker.get_circuit_state(store_id) == "CLOSED"
    circuit_breaker.record_adapter_result(store_id, False, latency_ms=100.0, error_message="503 Service Unavailable")

    assert circuit_breaker.get_circuit_state(store_id) == "OPEN"
    assert circuit_breaker.is_adapter_available(store_id) is False

    # Simulate cooldown expiration by setting pause_until to the past
    past_iso = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    db.pause_store(store_id, past_iso, reason="Testing cooldown expiry")

    # State transitions to HALF_OPEN
    assert circuit_breaker.get_circuit_state(store_id) == "HALF_OPEN"
    # Allows a single probe
    assert circuit_breaker.is_adapter_available(store_id) is True
    # Subsequent calls while probe in flight are throttled
    assert circuit_breaker.is_adapter_available(store_id) is False

    # Probe succeeds -> Circuit breaker resets to CLOSED
    circuit_breaker.record_adapter_result(store_id, True, latency_ms=80.0)
    assert circuit_breaker.get_circuit_state(store_id) == "CLOSED"
    assert circuit_breaker.is_adapter_available(store_id) is True


@pytest.mark.asyncio
async def test_duplicate_product_removal_and_normalization():
    """8. Duplicate offers for the same product across stores cluster into one unified product."""
    offer_a = _make_raw_offer("mock_a", "Portronics Bubble Pro Wireless Keyboard", 999.0, "https://mocka.com/kb")
    offer_b = _make_raw_offer("mock_b", "Portronics Bubble Pro Wireless Keyboard", 949.0, "https://mockb.com/kb")

    adapters = [
        MockStoreAdapter("mock_a", "Mock A", StoreStatus.SUCCESS, [offer_a]),
        MockStoreAdapter("mock_b", "Mock B", StoreStatus.SUCCESS, [offer_b]),
    ]

    resp = await run_search("portronics bluetooth keyboard", adapters, use_cache=False)
    assert resp.total_matches == 1
    assert len(resp.products) == 1
    # Best price overall across both stores
    assert resp.best_price == 949.0
    assert resp.products[0].best_price == 949.0
    assert len(resp.products[0].all_store_offers) == 2


def test_product_price_parsing():
    """9. Price parser correctly parses currency symbols, commas, decimals, and edge cases."""
    assert parse_price("₹ 1,299") == 1299.0
    assert parse_price("Rs. 1,499.50") == 1499.50
    assert parse_price("1,999") == 1999.0
    assert parse_price("₹899") == 899.0
    assert parse_price("Free") is None
    assert parse_price("") is None


def test_search_query_normalization():
    """10. Query parsing normalizes whitespace, case, brand and product type consistently."""
    q1 = parse_query("Portronics Bluetooth Keyboard")
    q2 = parse_query("portronics bluetooth keyboard")
    q3 = parse_query("  portronics   bluetooth   keyboard  ")

    assert q1.clean_query.lower() == "portronics bluetooth keyboard"
    assert q2.clean_query.lower() == "portronics bluetooth keyboard"
    assert q3.clean_query.lower() == "portronics bluetooth keyboard"

    assert q1.brand == "Portronics"
    assert q2.brand == "Portronics"
    assert q3.brand == "Portronics"

    assert q1.product_type == "bluetooth keyboard"
    assert q2.product_type == "bluetooth keyboard"
    assert q3.product_type == "bluetooth keyboard"


@pytest.mark.asyncio
async def test_concurrent_provider_requests():
    """11. Outbound provider requests run concurrently, bounded by max delay, not sum."""
    offer_a = _make_raw_offer("mock_a", "Keyboard A", 500.0, "https://mocka.com/1")
    offer_b = _make_raw_offer("mock_b", "Keyboard B", 600.0, "https://mockb.com/2")
    offer_c = _make_raw_offer("mock_c", "Keyboard C", 700.0, "https://mockc.com/3")

    # Each adapter sleeps for 0.1s
    adapters = [
        MockStoreAdapter("mock_a", "Mock A", StoreStatus.SUCCESS, [offer_a], delay_s=0.1),
        MockStoreAdapter("mock_b", "Mock B", StoreStatus.SUCCESS, [offer_b], delay_s=0.1),
        MockStoreAdapter("mock_c", "Mock C", StoreStatus.SUCCESS, [offer_c], delay_s=0.1),
    ]

    t0 = asyncio.get_event_loop().time()
    resp = await run_search("keyboard", adapters, use_cache=False)
    duration = asyncio.get_event_loop().time() - t0

    # If sequential, it would take >= 0.30s. If concurrent, it takes ~0.10s-0.20s.
    assert duration < 0.28
    assert resp.sources_successful == 3
