"""
Heartbeat-driven scanner status tests for the dedicated scheduler worker.

Covers the offline/online/scanning detection contract, the /api/v1/scheduler/status
response schema, exactly-one-job registration, next-scan timing, and scan timestamp
updates (spec tests A-F).
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from apscheduler.triggers.interval import IntervalTrigger
from fastapi.testclient import TestClient

from app import db
from app.config import settings
from app.main import app
from app.services import scheduler


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    scheduler.stop_app_scheduler()
    scheduler._last_started_at = None
    scheduler._last_completed_at = None
    scheduler._last_success = None
    scheduler._last_error = None
    scheduler._scan_state = "IDLE"
    yield
    scheduler.stop_app_scheduler()


def _fresh_worker_state():
    now = datetime.now(timezone.utc)
    db.touch_worker_heartbeat(
        worker_id="worker-heartbeat-test",
        pid=7777,
        status="RUNNING",
        started_at=now.isoformat(),
        next_scan_at=(now + timedelta(minutes=settings.deal_scan_interval_minutes)).isoformat(),
        interval_minutes=settings.deal_scan_interval_minutes,
        timezone=settings.scheduler_timezone,
    )


def test_exactly_one_deal_scan_job_registered():
    """TEST E: build_scheduler registers exactly one job at the settings interval."""
    sched = scheduler.build_scheduler(None)
    jobs = sched.get_jobs()
    assert len(jobs) == 1
    job = jobs[0]
    assert job.id == "deal_scan"
    assert isinstance(job.trigger, IntervalTrigger)
    assert job.trigger.interval.total_seconds() == settings.deal_scan_interval_minutes * 60
    assert job.max_instances == 1
    assert job.coalesce is True


def test_status_schema_contract():
    """TEST B baseline: response always exposes the heartbeat fields."""
    data = scheduler.get_scheduler_status().model_dump()
    for key in (
        "worker_online", "status", "last_heartbeat_at", "last_scan_started_at",
        "last_scan_completed_at", "next_scan_at", "interval_minutes", "timezone",
    ):
        assert key in data


def test_offline_without_heartbeat():
    """TEST A: API only (no worker heartbeat) => Scanner offline."""
    status = scheduler.get_scheduler_status()
    assert status.worker_online is False
    assert status.status == "offline"
    assert status.scheduler_running is False


def test_online_with_fresh_heartbeat():
    """TEST B: worker running => Scanner online."""
    _fresh_worker_state()
    status = scheduler.get_scheduler_status()
    assert status.worker_online is True
    assert status.status == "online"
    assert status.last_heartbeat_at is not None
    assert status.interval_minutes == settings.deal_scan_interval_minutes
    assert status.timezone == settings.scheduler_timezone


def test_offline_with_stale_heartbeat():
    """TEST C: worker stopped => Scanner offline after stale threshold."""
    stale = datetime.now(timezone.utc) - timedelta(hours=1)
    db.touch_worker_heartbeat(
        worker_id="worker-dead",
        pid=1,
        status="RUNNING",
        started_at=stale.isoformat(),
        next_scan_at=None,
        interval_minutes=settings.deal_scan_interval_minutes,
        timezone="Asia/Kolkata",
        last_heartbeat_at=stale.isoformat(),
    )
    status = scheduler.get_scheduler_status()
    assert status.worker_online is False
    assert status.status == "offline"
    assert status.last_heartbeat_at is not None  # still visible, just stale


def test_next_scan_at_approximately_interval_ahead():
    """TEST D: next_scan_at is ~interval_minutes ahead of the last heartbeat."""
    now = datetime.now(timezone.utc)
    _fresh_worker_state()
    status = scheduler.get_scheduler_status()
    next_dt = datetime.fromisoformat(status.next_scan_at)
    delta = next_dt - now
    expected = timedelta(minutes=settings.deal_scan_interval_minutes)
    assert expected - timedelta(seconds=2) <= delta <= expected + timedelta(seconds=2)


def test_scanning_status_when_worker_publishes_scannning():
    db.touch_worker_heartbeat(
        worker_id="worker-scanning",
        pid=11,
        status="SCANNING",
        started_at=datetime.now(timezone.utc).isoformat(),
        next_scan_at=None,
        interval_minutes=settings.deal_scan_interval_minutes,
        timezone="Asia/Kolkata",
    )
    status = scheduler.get_scheduler_status()
    assert status.worker_online is True
    assert status.status == "scanning"
    assert scheduler.get_scan_state() == "RUNNING"
    assert db.get_latest_scheduler_run() is None


def test_scan_updates_last_scan_timestamps():
    """TEST F: an actual scan updates last_scan_started_at / last_scan_completed_at."""
    async def mock_gather():
        return [], 2, 2, 0, 0

    import app.services.scheduler as sched_mod
    sched_mod._gather_candidate_deals = mock_gather

    status = asyncio.run(scheduler.deal_scan_job())

    wstate = db.get_worker_state()
    assert wstate is not None
    assert wstate["last_scan_started_at"] is not None
    assert wstate["last_scan_completed_at"] is not None
    assert wstate["last_scan_status"] == "success"
    assert wstate["status"] == "RUNNING"  # back to idle watch after completion

    assert status.last_scan_started_at is not None
    assert status.last_scan_completed_at is not None
    assert status.last_scan_status == "success"
    row = db.get_latest_scheduler_run()
    assert row is not None
    assert row["status"] == "success"
    assert row["next_run"] is not None


def test_manual_scan_without_worker_does_not_report_online():
    """"A scan triggered without a worker heartbeat must NOT flip status online."""
    async def mock_gather():
        return [], 1, 1, 0, 0

    import app.services.scheduler as sched_mod
    sched_mod._gather_candidate_deals = mock_gather

    asyncio.run(scheduler.deal_scan_job())
    status = scheduler.get_scheduler_status()
    assert status.worker_online is False
    assert status.status == "offline"
    assert status.last_scan_completed_at is not None  # scan data kept visible


def test_endpoint_reports_heartbeat_driven_state():
    client = TestClient(app)

    # offline before any heartbeat (TEST A)
    res_off = client.get("/api/v1/scheduler/status")
    assert res_off.status_code == 200
    assert res_off.json()["status"] == "offline"

    # online with heartbeat (TEST B)
    _fresh_worker_state()
    res_on = client.get("/api/v1/scheduler/status")
    data_on = res_on.json()
    assert data_on["status"] == "online"
    assert data_on["worker_online"] is True
    assert data_on["scheduler_running"] is True


def test_scan_state_endpoint_running_while_worker_publishes_scannning():
    client = TestClient(app)
    db.touch_worker_heartbeat(
        worker_id="worker-scanning-2",
        pid=22,
        status="SCANNING",
        started_at=datetime.now(timezone.utc).isoformat(),
        next_scan_at=None,
        interval_minutes=settings.deal_scan_interval_minutes,
        timezone="Asia/Kolkata",
    )
    res = client.get("/api/v1/scheduler/scan-state")
    assert res.status_code == 200
    assert res.json()["state"] == "RUNNING"