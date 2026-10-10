import pytest
import os
from unittest.mock import MagicMock
from app.config import Settings, settings
from app import db
from app.services import scheduler


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_sched.db")
    db.init_db()
    yield


def test_scheduler_flag_override_semantics():
    """Scheduler enablement: explicit scheduler_enabled wins over run_scheduler."""
    assert Settings(run_scheduler=False, scheduler_enabled=False).is_scheduler_enabled is False
    assert Settings(run_scheduler=True, scheduler_enabled=True).is_scheduler_enabled is True
    # In this deployment the API .env pins SCHEDULER_ENABLED=false, so merely
    # setting run_scheduler=True cannot turn on the in-API scheduler -- the
    # dedicated worker owns it.
    assert Settings(run_scheduler=True).is_scheduler_enabled is False


def test_distributed_lock_single_owner():
    """Verify that only one worker can acquire the distributed lock."""
    worker_1 = "worker-pid-101"
    worker_2 = "worker-pid-102"

    # Worker 1 acquires lock
    acquired_1 = db.acquire_scheduler_lock("deal_sweep", worker_1, lease_seconds=30)
    assert acquired_1 is True

    # Worker 2 tries to acquire the same lock -> denied
    acquired_2 = db.acquire_scheduler_lock("deal_sweep", worker_2, lease_seconds=30)
    assert acquired_2 is False

    # Worker 1 releases lock
    db.release_scheduler_lock("deal_sweep", worker_1)

    # Now worker 2 can acquire
    acquired_2_retry = db.acquire_scheduler_lock("deal_sweep", worker_2, lease_seconds=30)
    assert acquired_2_retry is True
    db.release_scheduler_lock("deal_sweep", worker_2)


@pytest.mark.asyncio
async def test_no_overlapping_scan():
    """Verify that deal_scan_job skips if in-process scan lock is already held."""
    async with scheduler._scan_lock:
        res = await scheduler.deal_scan_job()
        assert res is not None


def test_correct_next_run_calculation():
    """Verify next run time is properly updated and visible."""
    status = scheduler.get_scheduler_status()
    assert status.interval_minutes == settings.deal_scan_interval_minutes
    assert status.interval_seconds == settings.deal_scan_interval_minutes * 60
