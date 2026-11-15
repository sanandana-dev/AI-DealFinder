import pytest
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient

from app import db
from app.config import settings
from app.main import app, _startup, _shutdown
import app.services.scheduler as scheduler_module


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(settings, "enable_web_scheduler", False)
    db.init_db()
    # Ensure clean scheduler state
    if getattr(app.state, "scheduler", None) is not None:
        try:
            app.state.scheduler.shutdown()
        except Exception:
            pass
        app.state.scheduler = None
    scheduler_module._scheduler_instance = None
    yield
    if getattr(app.state, "scheduler", None) is not None:
        try:
            app.state.scheduler.shutdown()
        except Exception:
            pass
        app.state.scheduler = None
    scheduler_module._scheduler_instance = None


def _seed_worker_state(status: str = "RUNNING", heartbeat_offset_s: int = 0):
    """Insert a worker heartbeat at now + offset seconds (negative = stale)."""
    hb = datetime.now(timezone.utc) + timedelta(seconds=heartbeat_offset_s)
    db.touch_worker_heartbeat(
        worker_id="worker-test-1",
        pid=4242,
        status=status,
        started_at=hb.isoformat(),
        next_scan_at=(datetime.now(timezone.utc) + timedelta(minutes=settings.deal_scan_interval_minutes)).isoformat(),
        interval_minutes=settings.deal_scan_interval_minutes,
        timezone=settings.scheduler_timezone,
        last_heartbeat_at=hb.isoformat(),
    )


def test_api_process_does_not_start_scheduler_when_disabled():
    """The API must NOT embed the scheduler (separate worker owns it)."""
    with TestClient(app) as client:
        assert getattr(app.state, "scheduler", None) is None
        res = client.get("/api/v1/scheduler/status")
        assert res.status_code == 200
        data = res.json()
        assert data["worker_online"] is False
        assert data["status"] == "offline"


def test_worker_heartbeat_reports_online_through_api():
    _seed_worker_state()
    with TestClient(app) as client:
        res = client.get("/api/v1/scheduler/status")
        assert res.status_code == 200
        data = res.json()
        assert data["worker_online"] is True
        assert data["status"] == "online"
        assert data["scheduler_running"] is True
        assert data["last_heartbeat_at"] is not None
        assert data["interval_minutes"] == settings.deal_scan_interval_minutes
        assert data["timezone"] == settings.scheduler_timezone
        assert data["next_scan_at"] is not None
        assert data["next_run_at"] is not None


def test_stale_heartbeat_reports_offline_through_api():
    stale_s = -(settings.worker_stale_heartbeat_seconds + 30)
    _seed_worker_state(heartbeat_offset_s=stale_s)
    with TestClient(app) as client:
        res = client.get("/api/v1/scheduler/status")
        data = res.json()
        assert data["worker_online"] is False
        assert data["status"] == "offline"
        assert data["scheduler_running"] is False


def test_scanning_heartbeat_reports_scanning_through_api():
    _seed_worker_state()
    db.mark_worker_scanning(datetime.now(timezone.utc).isoformat())
    with TestClient(app) as client:
        data = client.get("/api/v1/scheduler/status").json()
        assert data["worker_online"] is True
        assert data["status"] == "scanning"
        assert data["last_scan_started_at"] is not None

        scan = client.get("/api/v1/scheduler/scan-state").json()
        assert scan["state"] == "RUNNING"


def test_startup_starts_single_job_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "scheduler_enabled", True)
    with TestClient(app) as client:
        sched = getattr(app.state, "scheduler", None)
        assert sched is not None
        assert sched.running is True
        jobs = sched.get_jobs()
        assert len(jobs) == 1
        assert jobs[0].id == "deal_scan"

        res = client.get("/api/v1/scheduler/status")
        assert res.status_code == 200
        data = res.json()
        assert data["scheduler_running"] is True
        assert data["worker_online"] is True


def test_app_startup_without_telegram_token(monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_token", "")
    monkeypatch.setattr(settings, "scheduler_enabled", True)
    with TestClient(app) as client:
        sched = getattr(app.state, "scheduler", None)
        assert sched is not None
        assert sched.running is True
        job = sched.get_job("deal_scan")
        assert job is not None
        # Job can be retrieved and executed without error
        assert list(job.args) == [None, "pro"]


@pytest.mark.asyncio
async def test_double_startup_does_not_duplicate_jobs(monkeypatch):
    monkeypatch.setattr(settings, "scheduler_enabled", True)
    await _startup()
    sched1 = getattr(app.state, "scheduler", None)
    assert sched1 is not None
    jobs_count1 = len(sched1.get_jobs())

    # Call _startup a second time (e.g. reload)
    await _startup()
    sched2 = getattr(app.state, "scheduler", None)
    assert sched2 is sched1
    assert len(sched2.get_jobs()) == jobs_count1
    assert len([j for j in sched2.get_jobs() if j.id == "deal_scan"]) == 1

    await _shutdown()


def test_shutdown_stops_scheduler(monkeypatch):
    monkeypatch.setattr(settings, "scheduler_enabled", True)
    with TestClient(app):
        sched = getattr(app.state, "scheduler", None)
        assert sched is not None
        assert sched.running is True

    # After exiting TestClient context manager, shutdown has run
    assert getattr(app.state, "scheduler", None) is None
    assert sched.running is False


def test_run_scheduler_disabled_flag(monkeypatch):
    monkeypatch.setattr(settings, "scheduler_enabled", False)
    with TestClient(app):
        sched = getattr(app.state, "scheduler", None)
        assert sched is None