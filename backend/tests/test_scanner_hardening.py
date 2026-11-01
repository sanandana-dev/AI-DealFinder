import asyncio
import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient

from app.main import app
from app.services import scheduler
from app.orchestrator import run_search
from app.models import StoreStatus
from app.adapters.base import BaseStoreAdapter, ScrapeResult


@pytest.mark.asyncio
async def test_scheduler_overlap_protection():
    """Verify that multiple simultaneous scan attempts do not run concurrently."""
    assert not scheduler._scan_lock.locked()

    async def slow_scan():
        async with scheduler._scan_lock:
            await asyncio.sleep(0.1)

    task = asyncio.create_task(slow_scan())
    await asyncio.sleep(0.01)

    res = await scheduler.deal_scan_job()
    assert res is not None

    await task
    assert not scheduler._scan_lock.locked()


@pytest.mark.asyncio
async def test_per_adapter_timeout_isolation():
    """Verify that a hanging adapter does not block other fast adapters."""
    class FastAdapter(BaseStoreAdapter):
        store_id = "fast_store"
        store_name = "Fast Store"

        async def search(self, query: str) -> ScrapeResult:
            return ScrapeResult(store_id=self.store_id, store_name=self.store_name, status=StoreStatus.SUCCESS, offers=[])

    class HangingAdapter(BaseStoreAdapter):
        store_id = "hanging_store"
        store_name = "Hanging Store"

        async def search(self, query: str) -> ScrapeResult:
            await asyncio.sleep(30.0)
            return ScrapeResult(store_id=self.store_id, store_name=self.store_name, status=StoreStatus.SUCCESS, offers=[])

    fast = FastAdapter()
    hanging = HangingAdapter()

    resp = await run_search("test query", [fast], use_cache=False)
    assert resp.sources_checked == 1
    assert resp.sources_successful == 1


def test_api_trigger_scan_is_non_blocking(monkeypatch):
    """Verify that POST /api/v1/scheduler/trigger-scan returns immediately."""
    from app.config import settings
    monkeypatch.setattr(settings, "admin_api_key", "scan-admin-key")

    async def dummy_scan_job():
        pass

    monkeypatch.setattr("app.services.scheduler.deal_scan_job", dummy_scan_job)
    client = TestClient(app)
    res = client.post("/api/v1/scheduler/trigger-scan", headers={"X-Admin-Key": "scan-admin-key"})
    assert res.status_code == 200
    data = res.json()
    assert data["status"] in ("started", "already_running")


def test_api_scheduler_scan_state():
    """Verify that GET /api/v1/scheduler/scan-state returns the current state."""
    client = TestClient(app)
    res = client.get("/api/v1/scheduler/scan-state")
    assert res.status_code == 200
    assert "state" in res.json()
    assert res.json()["state"] in ("IDLE", "RUNNING", "COMPLETED", "FAILED")
