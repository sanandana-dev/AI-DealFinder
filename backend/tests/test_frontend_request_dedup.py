"""
Tests for frontend request deduplication, dead endpoint elimination,
and polling rate integrity (Stage / User Request Verification).
"""

import re
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from app.main import app


def test_frontend_code_has_no_dead_big_discounts_fetch():
    """Verify that frontend/app.js does not fetch /deals/big-discounts since the dashboard

    only renders Trending Deals, Recent Audits (from trending), and Radar Anomalies.
    """
    app_js_path = Path(__file__).resolve().parents[2] / "frontend" / "app.js"
    assert app_js_path.exists(), f"app.js not found at {app_js_path}"
    content = app_js_path.read_text(encoding="utf-8")

    # The dead fetch was: `${API_BASE}/deals/big-discounts?min_discount=50` inside loadDashboardData
    assert "deals/big-discounts" not in re.sub(r"//.*", "", content), (
        "frontend/app.js still contains a dead fetch to /deals/big-discounts! "
        "The response is unused by the frontend UI and must be eliminated."
    )


def test_frontend_scanner_polling_does_not_duplicate_scan_state():
    """Verify that pollScannerStatus in frontend/app.js does not redundantly fetch

    both /scheduler/status and /scheduler/scan-state every cycle.
    /scheduler/status already includes worker_online and status ('scanning'/'online'/'offline').
    """
    app_js_path = Path(__file__).resolve().parents[2] / "frontend" / "app.js"
    content = app_js_path.read_text(encoding="utf-8")

    # Extract pollScannerStatus function body
    match = re.search(r"async function pollScannerStatus\(\)\s*\{(.*?)\n\}", content, re.DOTALL)
    assert match is not None, "pollScannerStatus function not found in app.js"
    poll_body = match.group(1)

    # In pollScannerStatus, we should NOT see fetch for scheduler/scan-state
    assert "/scheduler/scan-state" not in poll_body, (
        "pollScannerStatus should not redundantly fetch /scheduler/scan-state on every tick. "
        "/scheduler/status already returns status='scanning'."
    )


def test_frontend_has_dashboard_inflight_deduplication_and_caching():
    """Verify that loadDashboardData implements in-flight deduplication (_loadDashboardPromise)

    and TTL caching (DASHBOARD_CACHE_TTL_MS).
    """
    app_js_path = Path(__file__).resolve().parents[2] / "frontend" / "app.js"
    content = app_js_path.read_text(encoding="utf-8")

    assert "_loadDashboardPromise" in content, "Missing _loadDashboardPromise in app.js"
    assert "DASHBOARD_CACHE_TTL_MS" in content, "Missing DASHBOARD_CACHE_TTL_MS in app.js"
    assert "_isPollingScanner" in content, "Missing _isPollingScanner concurrency guard in app.js"
    assert "_syncAuthPromise" in content, "Missing _syncAuthPromise deduplication in app.js"


def test_backend_scheduler_status_carries_scanning_state():
    """Contract test: /api/v1/scheduler/status must provide status, worker_online,

    and scheduler_running so the frontend does not need a second scan-state call.
    """
    client = TestClient(app)
    res = client.get("/api/v1/scheduler/status")
    assert res.status_code == 200
    data = res.json()
    assert "status" in data
    assert "worker_online" in data
    assert "scheduler_running" in data
    assert data["status"] in ("online", "offline", "scanning")


def test_backend_health_and_radar_endpoints_contract():
    """Verify /api/v1/health and /api/v1/deal-radar contracts."""
    client = TestClient(app)
    h_res = client.get("/api/v1/health")
    assert h_res.status_code == 200
    assert h_res.json().get("status") in ("ok", "healthy")

    r_res = client.get("/api/v1/deal-radar?limit=6")
    assert r_res.status_code == 200
    r_data = r_res.json()
    assert "events" in r_data
    assert isinstance(r_data["events"], list)
