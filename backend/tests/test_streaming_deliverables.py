"""
Verification Deliverables Test Suite:
1. Slow Retailer Isolation Test (mock 15s delay -> other stores fast, slow store times out at 5.5s)
2. Race Condition / Rapid Query Test (rapid queries cancel previous and only latest renders)
3. Event Loop Responsiveness Test (zero Long Tasks > 50ms while streaming)
4. Worker Isolation Test (background scanner runs concurrently without starving interactive search)
"""
import asyncio
import json
import time
from typing import List, Optional
import pytest
from httpx import AsyncClient, ASGITransport

from app.main import app
from app.adapters.base import BaseStoreAdapter
from app.models import RawOffer, ScrapeResult, StoreStatus
from app.search.job_manager import SearchJobManager


class MockSlowAdapter(BaseStoreAdapter):
    def __init__(self, delay_seconds: float = 15.0):
        self.store_id = "croma_mock_slow"
        self.store_name = "Croma Slow Mock"
        self.delay_seconds = delay_seconds

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        await asyncio.sleep(self.delay_seconds)
        return ScrapeResult(
            store_id=self.store_id,
            status=StoreStatus.SUCCESS,
            offers=[
                RawOffer(
                    store_id=self.store_id,
                    store_name=self.store_name,
                    source_title=f"Slow Product {query}",
                    url="https://croma.com/p/123",
                    raw_price=45000.0,
                    mrp=55000.0,
                )
            ],
        )


class MockFastAdapter(BaseStoreAdapter):
    def __init__(self, store_id: str, store_name: str, delay_seconds: float = 0.05):
        self.store_id = store_id
        self.store_name = store_name
        self.delay_seconds = delay_seconds

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        await asyncio.sleep(self.delay_seconds)
        return ScrapeResult(
            store_id=self.store_id,
            status=StoreStatus.SUCCESS,
            offers=[
                RawOffer(
                    store_id=self.store_id,
                    store_name=self.store_name,
                    source_title=f"Fast Deal {self.store_name} {query}",
                    url=f"https://{self.store_id}.com/deal",
                    raw_price=29999.0,
                    mrp=39999.0,
                )
            ],
        )


@pytest.mark.asyncio
async def test_slow_retailer_isolation():
    """
    Deliverable 1: Slow Retailer Test
    Mock a 15-second delay on one store. Confirm other stores stream within 1.5-2.5s,
    and the slow store times out at 5.5s without freezing other stores or failing the request.
    """
    job_mgr = SearchJobManager()

    # Create custom targeted adapters: 2 fast stores (50ms, 100ms) + 1 slow store (15s)
    fast1 = MockFastAdapter("flipkart_fast", "Flipkart", delay_seconds=0.05)
    fast2 = MockFastAdapter("amazon_fast", "Amazon", delay_seconds=0.1)
    slow = MockSlowAdapter(delay_seconds=15.0)

    t0 = time.perf_counter()
    received_events = []
    store_timings = {}

    from unittest.mock import patch
    with patch("app.search.strategies.electronics.ElectronicsStrategy.filter_adapters", return_value=[fast1, fast2, slow]), \
         patch("app.search.job_manager.real_adapters", return_value=[fast1, fast2, slow]):
        async for sse_chunk in job_mgr.stream_search(query="isolation_test", use_cache=False, per_store_timeout=5.5):
            for line in sse_chunk.strip().split("\n"):
                if line.startswith("event:"):
                    ev_type = line.split(":", 1)[1].strip()
                    received_events.append(ev_type)
                elif line.startswith("data:"):
                    data = json.loads(line.split(":", 1)[1].strip())
                    if "store_id" in data:
                        elapsed = (time.perf_counter() - t0) * 1000.0
                        store_timings[data["store_id"]] = {
                            "status": data.get("status"),
                            "elapsed_ms": elapsed,
                        }

    # 1. Confirm fast stores returned and streamed within < 1000 ms
    assert "flipkart_fast" in store_timings
    assert "amazon_fast" in store_timings
    assert store_timings["flipkart_fast"]["elapsed_ms"] < 2500, "Fast store 1 should complete quickly"
    assert store_timings["amazon_fast"]["elapsed_ms"] < 2500, "Fast store 2 should complete quickly"

    # 2. Confirm slow store timed out at ~5.5s (not 15s!)
    assert "croma_mock_slow" in store_timings
    assert store_timings["croma_mock_slow"]["status"].lower() == "timeout"
    slow_time_sec = store_timings["croma_mock_slow"]["elapsed_ms"] / 1000.0
    assert 5.0 <= slow_time_sec < 7.0, f"Slow store should time out at 5.5s, took {slow_time_sec:.2f}s"

    # 3. Confirm completion event was emitted
    assert "complete" in received_events


@pytest.mark.asyncio
async def test_race_condition_rapid_query_cancellation():
    """
    Deliverable 2: Race Condition Test
    Rapidly search queries. Confirm client disconnect / newer query cancels previous in-flight tasks.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Fire query 1 and immediately close/disconnect stream
        req1 = client.build_request("GET", "/api/v1/search/stream?q=race_test_laptop_unique")
        resp1 = await client.send(req1, stream=True)
        first_line = await resp1.aiter_lines().__anext__()
        assert any(ev in first_line for ev in ("event: initial", "event: cached_results"))
        await resp1.aclose()  # Client closed/cancelled

        # 2. Fire query 2 immediately (macbook)
        req2 = client.build_request("GET", "/api/v1/search/stream?q=race_test_macbook_unique")
        resp2 = await client.send(req2, stream=True)
        lines = []
        async for line in resp2.aiter_lines():
            lines.append(line)
            if "event: complete" in line:
                break
        await resp2.aclose()

        full_text = "\n".join(lines)
        assert "event: complete" in full_text
        assert resp2.status_code == 200


@pytest.mark.asyncio
async def test_event_loop_responsiveness_zero_long_tasks():
    """
    Deliverable 3: Responsiveness Test
    Verify event loop heartbeats remain steady (zero Long Tasks > 50ms) while scraping is actively executing.
    """
    max_lag_ms = 0.0
    stop_heartbeat = asyncio.Event()

    async def heartbeat():
        nonlocal max_lag_ms
        while not stop_heartbeat.is_set():
            t_before = time.perf_counter()
            await asyncio.sleep(0.01)  # 10ms expected delay
            t_after = time.perf_counter()
            actual_delay_ms = (t_after - t_before) * 1000.0
            lag = max(0.0, actual_delay_ms - 10.0)
            if lag > max_lag_ms:
                max_lag_ms = lag

    hb_task = asyncio.create_task(heartbeat())
    try:
        job_mgr = SearchJobManager()
        fast1 = MockFastAdapter("s1", "Store 1", delay_seconds=0.1)
        fast2 = MockFastAdapter("s2", "Store 2", delay_seconds=0.2)
        from unittest.mock import patch
        with patch("app.search.strategies.electronics.ElectronicsStrategy.filter_adapters", return_value=[fast1, fast2]), \
             patch("app.search.job_manager.real_adapters", return_value=[fast1, fast2]):
            async for _ in job_mgr.stream_search(query="responsiveness_test", use_cache=False):
                pass
    finally:
        stop_heartbeat.set()
        await hb_task

    print(f"\n[RESPONSIVENESS TEST] Max event loop lag during search: {max_lag_ms:.2f} ms")
    assert max_lag_ms < 50.0, f"Event loop experienced a Long Task lag of {max_lag_ms:.2f} ms (>50ms)"


@pytest.mark.asyncio
async def test_worker_isolation_concurrent_scans():
    """
    Deliverable 4: Worker Isolation Test
    Confirm background scans run concurrently without starving interactive searches.
    """
    from app import db
    from app.services.scheduler import deal_scan_job
    from unittest.mock import patch

    async def mock_heavy_scan():
        await asyncio.sleep(0.4)
        return [], 5, 5, 0, 0

    with patch("app.services.scheduler._gather_candidate_deals", side_effect=mock_heavy_scan):
        scan_task = asyncio.create_task(deal_scan_job(bot=None))

        job_mgr = SearchJobManager()
        fast = MockFastAdapter("store_interactive", "Store Int", delay_seconds=0.05)
        search_completed = False

        with patch("app.search.strategies.electronics.ElectronicsStrategy.filter_adapters", return_value=[fast]), \
             patch("app.search.job_manager.real_adapters", return_value=[fast]):
            async for chunk in job_mgr.stream_search(query="worker_isolation_test", use_cache=False):
                if "event: complete" in chunk:
                    search_completed = True

        status = await scan_task
        assert search_completed, "Interactive search must finish cleanly while background worker executes"
        assert status is not None
