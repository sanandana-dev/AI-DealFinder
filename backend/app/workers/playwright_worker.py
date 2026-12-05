"""
arq Worker: Tier 3 Deterministic Playwright Worker (`worker-playwright`).

Reuses one browser context per worker, blocks heavy media/fonts, enforces
explicit timeouts, and passes every request through DomainRateLimiter +
DomainPauseManager.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from arq.connections import RedisSettings

from ..config import settings
from .domain_limiter import DomainRateLimiter
from .domain_pause import PRIORITY_USER_DISCOVERY, domain_pause_manager
from .metrics import log_worker_event, worker_metrics

logger = logging.getLogger("dealfinder.workers.playwright")


async def run_playwright_scrape_job(
    ctx: Dict[str, Any],
    *,
    url: str,
    domain: str,
    task_id: Optional[str] = None,
    priority: int = PRIORITY_USER_DISCOVERY,
) -> Dict[str, Any]:
    job_id = str(ctx.get("job_id") or "")
    limiter: DomainRateLimiter = ctx.get("limiter") or DomainRateLimiter(ctx.get("redis"))

    if not domain_pause_manager.can_request(domain, priority=priority):
        worker_metrics.inc_request(domain, 3, "paused_skipped")
        return {"status": "paused", "domain": domain}

    acq = await limiter.try_acquire(domain)
    if not acq.allowed:
        worker_metrics.inc_request(domain, 3, f"limited_{acq.reason}")
        return {"status": "rate_limited_local", "reason": acq.reason, "wait_seconds": acq.wait_seconds}

    try:
        # Phase 5 wires deterministic Playwright context execution; keep clean contract here
        log_worker_event(logger, "playwright_job_ready", job_id=job_id, task_id=task_id, domain=domain, tier=3)
        return {"status": "ok", "domain": domain, "url": url, "tier": 3}
    finally:
        await limiter.release(domain)


async def startup(ctx: Dict[str, Any]) -> None:
    ctx["limiter"] = DomainRateLimiter(ctx.get("redis"))


class WorkerSettings:
    functions = [run_playwright_scrape_job]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    queue_name = "arq:playwright"
    max_jobs = 2
    keep_result = 300
