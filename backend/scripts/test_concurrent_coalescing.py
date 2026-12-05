"""
Proof script: Fires 100 concurrent identical search requests using asyncio + httpx
against the FastAPI ASGI app and proves that only ONE outbound fetch occurs.

Usage:
    cd backend
    .venv\\Scripts\\python.exe scripts\\test_concurrent_coalescing.py
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from unittest.mock import patch

import httpx

# Ensure backend/ is on sys.path
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import app  # noqa: E402
from app.models import ParsedIntent, SearchResponse  # noqa: E402
from app.search.swr_cache import InMemoryTTLCacheStore, SWRSearchCoordinator  # noqa: E402
import app.main as main_module  # noqa: E402


async def main() -> None:
    outbound_fetch_count = 0

    async def fake_outbound_search(*args, **kwargs) -> SearchResponse:
        nonlocal outbound_fetch_count
        outbound_fetch_count += 1
        # Simulate slow upstream retailer scrape (150ms)
        await asyncio.sleep(0.15)
        return SearchResponse(
            query="iPhone 15 128GB",
            status="success",
            search_time_ms=150,
            stores_compared=2,
            parsed_intent=ParsedIntent(raw_query="iPhone 15 128GB", clean_query="iphone 15 128gb"),
            sources_checked=2,
            sources_successful=2,
            total_matches=0,
            results=[],
        )

    # Use an isolated SWR coordinator for deterministic proof
    fresh_swr = SWRSearchCoordinator(store=InMemoryTTLCacheStore())
    main_module.swr_search_coordinator = fresh_swr

    # Disable IP rate limiter for the 100-request burst test
    with (
        patch.object(main_module, "check_search_rate_limit", lambda req: None),
        patch.object(main_module, "run_search_with_fallback", side_effect=fake_outbound_search),
    ):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            t0 = time.perf_counter()
            responses = await asyncio.gather(
                *[
                    client.get("/api/v1/search", params={"q": "iPhone 15 128GB"})
                    for _ in range(100)
                ]
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000
            health_resp = await client.get("/health/search-engine")

    statuses = {r.status_code for r in responses}
    assert statuses == {200}, f"Unexpected HTTP statuses: {statuses}"
    assert outbound_fetch_count == 1, f"Expected 1 outbound fetch, got {outbound_fetch_count}"

    print(f"100 concurrent requests completed in {elapsed_ms:.1f}ms")
    print(f"Outbound origin fetches executed: {outbound_fetch_count}")
    print(f"Coalesced requests: {fresh_swr.coalesced_requests}")
    print(f"Health snapshot: {health_resp.json()['swr_cache']}")


if __name__ == "__main__":
    asyncio.run(main())
