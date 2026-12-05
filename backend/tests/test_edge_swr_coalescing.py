from __future__ import annotations

import asyncio
import time
from unittest.mock import patch

import httpx
import pytest

import app.main as main_module
from app.models import ParsedIntent, SearchResponse
from app.search.swr_cache import (
    InMemoryTTLCacheStore,
    SWRSearchCoordinator,
    normalize_canonical_query,
)
from app.services.retailer_guard import RetailerGuard


def _dummy_response(query: str) -> SearchResponse:
    return SearchResponse(
        query=query,
        status="success",
        search_time_ms=12,
        stores_compared=1,
        parsed_intent=ParsedIntent(raw_query=query, clean_query=query.lower()),
        sources_checked=1,
        sources_successful=1,
        total_matches=0,
        results=[],
    )


def test_canonical_query_normalization():
    assert normalize_canonical_query("iPhone 15 128GB") == "iphone-15-128gb"
    assert normalize_canonical_query("  iphone   15 128 gb! ") == "iphone-15-128gb"
    assert normalize_canonical_query("Iphone15") == "iphone-15"


@pytest.mark.asyncio
async def test_100_concurrent_requests_trigger_only_one_outbound_fetch():
    calls = 0

    async def fake_search(*args, **kwargs):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.08)
        return _dummy_response("iPhone 15 128GB")

    coord = SWRSearchCoordinator(store=InMemoryTTLCacheStore())
    orig_coord = main_module.swr_search_coordinator
    main_module.swr_search_coordinator = coord
    try:
        with (
            patch.object(main_module, "check_search_rate_limit", lambda req: None),
            patch.object(main_module, "run_search_with_fallback", side_effect=fake_search),
        ):
            transport = httpx.ASGITransport(app=main_module.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                resps = await asyncio.gather(
                    *[client.get("/api/v1/search", params={"q": "iPhone 15 128GB"}) for _ in range(100)]
                )
        assert all(r.status_code == 200 for r in resps)
        assert calls == 1
        assert coord.coalesced_requests == 99
    finally:
        main_module.swr_search_coordinator = orig_coord


@pytest.mark.asyncio
async def test_swr_fresh_and_stale_background_refresh():
    calls = 0

    async def fetcher():
        nonlocal calls
        calls += 1
        return _dummy_response("galaxy s24")

    coord = SWRSearchCoordinator(
        store=InMemoryTTLCacheStore(stale_ttl_seconds=60),
        fresh_ttl_seconds=1,
        stale_ttl_seconds=60,
    )

    # 1. Miss
    _, status1, _ = await coord.execute_swr("galaxy-s24", "galaxy-s24", fetcher)
    assert status1 == "miss"
    assert calls == 1

    # 2. Fresh hit
    _, status2, _ = await coord.execute_swr("galaxy-s24", "galaxy-s24", fetcher)
    assert status2 == "fresh"
    assert calls == 1

    # 3. Age entry past fresh_ttl (1s) -> Stale hit triggers 1 background refresh
    entry = await coord.store.get_entry("galaxy-s24")
    assert entry is not None
    entry.fetched_at = time.time() - 5.0
    await coord.store.set_entry("galaxy-s24", entry)

    _, status3, _ = await coord.execute_swr("galaxy-s24", "galaxy-s24", fetcher)
    assert status3 == "stale"

    # Let background task finish
    await asyncio.sleep(0.05)
    assert calls == 2


@pytest.mark.asyncio
async def test_retailer_guard_circuit_breaker_and_rate_limiter():
    guard = RetailerGuard(
        min_interval_seconds=0.05,
        failure_threshold=3,
        failure_window_seconds=120.0,
        cooldown_seconds=1200.0,
    )

    t0 = 1000.0
    assert guard.allow_request("www.amazon.in", now=t0) is True

    # 3 failures within 2 minutes -> trips OPEN for 20 minutes
    guard.record_failure("www.amazon.in", reason="rate_limited", status_code=429, now=t0 + 1)
    guard.record_failure("www.amazon.in", reason="blocked", status_code=403, now=t0 + 10)
    state = guard.record_failure("www.amazon.in", reason="captcha", status_code=200, now=t0 + 20)
    assert state == "OPEN"
    assert guard.allow_request("amazon.in", now=t0 + 30) is False
    # Other healthy retailers remain unaffected
    assert guard.allow_request("flipkart.com", now=t0 + 30) is True

    # After 20 minutes (1200s), circuit transitions to HALF_OPEN
    assert guard.allow_request("amazon.in", now=t0 + 20 + 1201) is True
    guard.record_success("amazon.in")
    assert guard.get_status(now=t0 + 20 + 1201)["amazon.in"]["state"] == "CLOSED"


@pytest.mark.asyncio
async def test_health_search_engine_endpoint():
    transport = httpx.ASGITransport(app=main_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get("/health/search-engine")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "swr_cache" in body
    assert "retailer_guard" in body
