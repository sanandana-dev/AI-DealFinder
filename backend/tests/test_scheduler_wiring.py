import pytest
from fastapi.testclient import TestClient

from app import db
from app.config import settings
from app.main import app, _startup, _shutdown
import app.services.scheduler as scheduler_module


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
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


def test_app_startup_registers_deal_scan_job():
    with TestClient(app) as client:
        sched = getattr(app.state, "scheduler", None)
        assert sched is not None
        assert sched.running is True
        job = sched.get_job("deal_scan")
        assert job is not None
        assert job.id == "deal_scan"

        # Verify endpoint reports scheduler running
        res = client.get("/api/v1/scheduler/status")
        assert res.status_code == 200
        data = res.json()
        assert data["scheduler_running"] is True


def test_app_startup_without_telegram_token(monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_token", "")
    with TestClient(app) as client:
        sched = getattr(app.state, "scheduler", None)
        assert sched is not None
        assert sched.running is True
        job = sched.get_job("deal_scan")
        assert job is not None
        # Job can be retrieved and executed without error
        assert list(job.args) == [None, "pro"]


@pytest.mark.asyncio
async def test_double_startup_does_not_duplicate_jobs():
    await _startup()
    sched1 = getattr(app.state, "scheduler", None)
    assert sched1 is not None
    jobs_count1 = len(sched1.get_jobs())

    # Call _startup a second time (e.g. reload)
    await _startup()
    sched2 = getattr(app.state, "scheduler", None)
    assert sched2 is sched1
    jobs_count2 = len(sched2.get_jobs())
    assert jobs_count1 == jobs_count2
    assert len([j for j in sched2.get_jobs() if j.id == "deal_scan"]) == 1

    await _shutdown()


def test_shutdown_stops_scheduler():
    with TestClient(app):
        sched = getattr(app.state, "scheduler", None)
        assert sched is not None
        assert sched.running is True

    # After exiting TestClient context manager, shutdown has run
    assert getattr(app.state, "scheduler", None) is None
    assert sched.running is False


def test_run_scheduler_disabled_flag(monkeypatch):
    monkeypatch.setattr(settings, "run_scheduler", False)
    with TestClient(app):
        sched = getattr(app.state, "scheduler", None)
        assert sched is None
