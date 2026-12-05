"""
arq Worker: Tier 1/2 Plain HTTP + Structured Data Worker (`worker-http`).

All outbound requests pass through DomainRateLimiter + DomainPauseManager +
RetryPolicy + conditional HTTP headers (ETag / If-Modified-Since).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import httpx
from arq.connections import RedisSettings

from ..config import settings
from .domain_limiter import DomainRateLimiter
from .domain_pause import PRIORITY_USER_DISCOVERY, domain_pause_manager
from .metrics import log_worker_event, worker_metrics
from .retry_policy import compute_backoff_seconds, should_retry_http_outcome

logger = logging.getLogger("dealfinder.workers.http")


async def run_http_fetch_job(
    ctx: Dict[str, Any],
    *,
    url: str,
    store_id: str,
    task_id: Optional[str] = None,
    priority: int = PRIORITY_USER_DISCOVERY,
    etag: Optional[str] = None,
    last_modified: Optional[str] = None,
    max_attempts: int = 3,
) -> Dict[str, Any]:
    domain = (urlparse(url).netloc or store_id).lower().removeprefix("www.")
    job_id = str(ctx.get("job_id") or "")
    limiter: DomainRateLimiter = ctx.get("limiter") or DomainRateLimiter(ctx.get("redis"))

    if not domain_pause_manager.can_request(domain, priority=priority):
        worker_metrics.inc_request(domain, 2, "paused_skipped")
        log_worker_event(logger, "domain_paused_skip", job_id=job_id, task_id=task_id, domain=domain, tier=2)
        return {"status": "paused", "domain": domain, "url": url}

    acq = await limiter.try_acquire(domain)
    if not acq.allowed:
        worker_metrics.inc_request(domain, 2, f"limited_{acq.reason}")
        return {"status": "rate_limited_local", "reason": acq.reason, "wait_seconds": acq.wait_seconds}

    headers = {"User-Agent": settings.scraper_user_agent}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified

    attempt = int(ctx.get("job_try") or 1)
    try:
        async with httpx.AsyncClient(headers=headers, timeout=settings.scrape_timeout_seconds, follow_redirects=True) as client:
            resp = await client.get(url)

        if resp.status_code == 304:
            domain_pause_manager.record_success(domain)
            worker_metrics.inc_request(domain, 2, "not_modified_304")
            return {"status": "not_modified", "http_status": 304, "domain": domain}

        if resp.status_code == 200:
            domain_pause_manager.record_success(domain)
            worker_metrics.inc_request(domain, 2, "ok_200")
            log_worker_event(logger, "http_fetch_ok", job_id=job_id, task_id=task_id, domain=domain, tier=2, attempt=attempt)
            return {
                "status": "ok",
                "http_status": 200,
                "etag": resp.headers.get("ETag"),
                "last_modified": resp.headers.get("Last-Modified"),
                "html_length": len(resp.text),
                "html": resp.text,
            }

        # Handle 403 / 429 / 5xx
        if resp.status_code in (403, 429):
            rec = domain_pause_manager.record_restriction(domain, f"http_{resp.status_code}")
            if rec.status == "PAUSED":
                worker_metrics.inc_pause(domain)
        retry = should_retry_http_outcome(resp.status_code, attempt=attempt, max_attempts=max_attempts)
        if retry:
            wait_s = compute_backoff_seconds(attempt, retry_after_header=resp.headers.get("Retry-After"))
            worker_metrics.inc_retry(domain, wait_s)
            worker_metrics.inc_request(domain, 2, f"retry_{resp.status_code}")
            return {"status": "retry_scheduled", "http_status": resp.status_code, "wait_seconds": wait_s}

        worker_metrics.inc_request(domain, 2, f"failed_{resp.status_code}")
        return {"status": "blocked_or_failed", "http_status": resp.status_code}
    except httpx.TimeoutException:
        worker_metrics.inc_request(domain, 2, "timeout")
        return {"status": "timeout", "http_status": 408}
    finally:
        await limiter.release(domain)


async def startup(ctx: Dict[str, Any]) -> None:
    ctx["limiter"] = DomainRateLimiter(ctx.get("redis"))


class WorkerSettings:
    functions = [run_http_fetch_job]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    queue_name = "arq:http"
    max_jobs = 10
    keep_result = 300
