import asyncio
import pytest
from unittest.mock import AsyncMock, patch
from starlette.testclient import TestClient

from app.main import app
from app.adapters.base import BaseStoreAdapter
from app.models import ScrapeResult, StoreStatus
from app.orchestrator import run_search
from app.search.single_flight import SingleFlight


@pytest.mark.asyncio
async def test_run_search_cancels_pending_tasks_on_cancelled_error():
    """Verify that when run_search is cancelled, spawned tasks are properly cancelled."""
    started_slow_task = asyncio.Event()
    slow_task_was_cancelled = False

    class SlowAdapter(BaseStoreAdapter):
        store_id = "slow_store"
        store_name = "Slow Store"

        async def search(self, query: str) -> ScrapeResult:
            nonlocal slow_task_was_cancelled
            started_slow_task.set()
            try:
                await asyncio.sleep(10.0)
            except asyncio.CancelledError:
                slow_task_was_cancelled = True
                raise
            return ScrapeResult(store_id=self.store_id, store_name=self.store_name, status=StoreStatus.SUCCESS, offers=[])

    adapter = SlowAdapter()
    search_task = asyncio.create_task(run_search("test cancel", [adapter], use_cache=False))

    await started_slow_task.wait()
    search_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await search_task

    assert slow_task_was_cancelled is True


@pytest.mark.asyncio
async def test_single_flight_follower_cancellation_does_not_cancel_leader():
    """Verify that if a follower client cancels, the leader finishes and cache stays valid."""
    sf = SingleFlight()
    leader_started = asyncio.Event()
    leader_finished = False

    async def slow_work():
        nonlocal leader_finished
        leader_started.set()
        await asyncio.sleep(0.1)
        leader_finished = True
        return "success"

    # Start leader task
    leader_task = asyncio.create_task(sf.execute("test_key", slow_work))
    await leader_started.wait()

    # Start follower task and cancel it immediately
    follower_task = asyncio.create_task(sf.execute("test_key", slow_work))
    await asyncio.sleep(0.01)
    follower_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await follower_task

    # Leader must still complete successfully
    result = await leader_task
    assert result == "success"
    assert leader_finished is True
    assert sf.active_count == 0


@pytest.mark.asyncio
async def test_single_flight_leader_cancellation_propagates_to_future():
    """Verify that if the leader cancels, the future is cancelled and active map is cleared."""
    sf = SingleFlight()
    leader_started = asyncio.Event()

    async def hung_work():
        leader_started.set()
        await asyncio.sleep(10.0)
        return "never"

    leader_task = asyncio.create_task(sf.execute("hung_key", hung_work))
    await leader_started.wait()

    leader_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader_task

    assert sf.active_count == 0


def test_api_endpoint_cancellation_returns_clean_499():
    """Verify that if an endpoint encounters CancelledError, it returns HTTP 499."""
    client = TestClient(app)
    with patch("app.main.search_router.route_and_search", side_effect=asyncio.CancelledError):
        res = client.get("/api/v1/search?q=cancelled+test")
        assert res.status_code == 499
        assert "Client Closed Request" in res.text
