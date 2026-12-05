from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

import app.main as main_module
from app.workers import build_scrape_job_id
from app.workers.domain_limiter import DomainLimitConfig, DomainRateLimiter
from app.workers.domain_pause import (
    ESCALATION_COOLDOWNS_SECONDS,
    PRIORITY_CATEGORY_SWEEP,
    PRIORITY_USER_DISCOVERY,
    DomainPauseManager,
)
from app.workers.retry_policy import compute_backoff_seconds, parse_retry_after, should_retry_http_outcome


@pytest.mark.asyncio
async def test_domain_rate_limiter_concurrency_interval_and_budget():
    limiter = DomainRateLimiter(
        default_config=DomainLimitConfig(max_concurrency=1, min_interval_seconds=3.0, jitter_ratio=0.0, daily_budget=2)
    )
    t0 = 1000.0

    # 1. First acquire succeeds
    r1 = await limiter.try_acquire("amazon.in", now=t0)
    assert r1.allowed is True

    # 2. Concurrent acquire blocked by max_concurrency=1
    r2 = await limiter.try_acquire("amazon.in", now=t0 + 0.1)
    assert r2.allowed is False
    assert r2.reason == "concurrency"

    # 3. Release, then try before 3.0s interval -> blocked by interval
    await limiter.release("amazon.in")
    r3 = await limiter.try_acquire("amazon.in", now=t0 + 1.0)
    assert r3.allowed is False
    assert r3.reason == "interval"
    assert r3.wait_seconds > 1.5

    # 4. After interval -> second acquire succeeds (consumes budget=2)
    r4 = await limiter.try_acquire("amazon.in", now=t0 + 3.5)
    assert r4.allowed is True
    await limiter.release("amazon.in")

    # 5. Third acquire on same day -> blocked by daily_budget=2
    r5 = await limiter.try_acquire("amazon.in", now=t0 + 10.0)
    assert r5.allowed is False
    assert r5.reason == "daily_budget"


def test_retry_after_parsing_and_retry_policy():
    now = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)
    assert parse_retry_after("120", now=now) == 120.0
    assert parse_retry_after("Fri, 04 Dec 2026 12:01:30 GMT", now=now) == 90.0
    assert parse_retry_after("invalid", now=now) is None

    wait = compute_backoff_seconds(1, base_seconds=2.0, retry_after_header="45", now=now)
    assert wait >= 45.0

    # 429 & 503 & timeouts retry; 403 & CAPTCHA do NOT retry immediately
    assert should_retry_http_outcome(429, attempt=1, max_attempts=3) is True
    assert should_retry_http_outcome(503, attempt=1, max_attempts=3) is True
    assert should_retry_http_outcome(None, timed_out=True, attempt=1, max_attempts=3) is True
    assert should_retry_http_outcome(403, attempt=1, max_attempts=3) is False
    assert should_retry_http_outcome(200, is_captcha=True, attempt=1, max_attempts=3) is False


def test_escalating_domain_pause_half_open_and_priority_shedding():
    mgr = DomainPauseManager(failure_threshold=3, failure_window_seconds=120.0)
    t0 = 10_000.0

    assert mgr.can_request("flipkart.com", priority=PRIORITY_CATEGORY_SWEEP, now=t0) is True
    mgr.record_restriction("flipkart.com", "http_429", now=t0 + 1)
    mgr.record_restriction("flipkart.com", "http_429", now=t0 + 2)

    # Under pressure (2/3 failures), category sweeps are shed while user discovery still runs
    assert mgr.can_request("flipkart.com", priority=PRIORITY_CATEGORY_SWEEP, now=t0 + 3) is False
    assert mgr.can_request("flipkart.com", priority=PRIORITY_USER_DISCOVERY, now=t0 + 3) is True

    # 3rd failure trips PAUSED for 15 minutes (ESCALATION_COOLDOWNS_SECONDS[0])
    rec = mgr.record_restriction("flipkart.com", "http_403", now=t0 + 4)
    assert rec.status == "PAUSED"
    assert rec.paused_until == t0 + 4 + ESCALATION_COOLDOWNS_SECONDS[0]
    assert mgr.can_request("flipkart.com", priority=PRIORITY_USER_DISCOVERY, now=t0 + 10) is False

    # After 15m -> HALF_OPEN allows 1 probe, blocks concurrent second
    t_probe = t0 + 4 + ESCALATION_COOLDOWNS_SECONDS[0] + 1
    assert mgr.can_request("flipkart.com", priority=PRIORITY_USER_DISCOVERY, now=t_probe) is True
    assert mgr.can_request("flipkart.com", priority=PRIORITY_USER_DISCOVERY, now=t_probe) is False

    # Probe fails -> escalates to Level 1 (1 hour)
    rec2 = mgr.record_restriction("flipkart.com", "http_403", now=t_probe + 1)
    assert rec2.status == "PAUSED"
    assert rec2.paused_until == t_probe + 1 + ESCALATION_COOLDOWNS_SECONDS[1]


def test_scrape_job_dedup_id_deterministic():
    j1 = build_scrape_job_id("amazon_in", "https://www.amazon.in/dp/B001")
    j2 = build_scrape_job_id("amazon_in", "https://www.amazon.in/dp/B001")
    j3 = build_scrape_job_id("flipkart", "https://www.flipkart.com/p/itm1")
    assert j1 == j2
    assert j1 != j3


@pytest.mark.asyncio
async def test_admin_domain_pause_resume_and_prometheus_metrics(monkeypatch):
    monkeypatch.setattr(main_module.settings, "admin_api_key", "secret-admin")
    transport = httpx.ASGITransport(app=main_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Unauthenticated rejected
        unauth = await client.post("/api/v1/admin/domains/croma.com/pause")
        assert unauth.status_code in (401, 403)

        # Authenticated pause & resume
        p_resp = await client.post(
            "/api/v1/admin/domains/croma.com/pause?duration_seconds=600",
            headers={"X-Admin-Key": "secret-admin"},
        )
        assert p_resp.status_code == 200
        assert p_resp.json()["status"] == "PAUSED"

        m_resp = await client.get("/metrics")
        assert m_resp.status_code == 200
        assert 'dealfinder_domain_paused{domain="croma.com"} 1' in m_resp.text

        r_resp = await client.post(
            "/api/v1/admin/domains/croma.com/resume",
            headers={"X-Admin-Key": "secret-admin"},
        )
        assert r_resp.status_code == 200
        assert r_resp.json()["status"] == "CLOSED"
