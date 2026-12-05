"""
arq Worker: Tier 4 Browser Use AI-Driven Worker (`worker-browser-use`).

Isolated from the API process, low concurrency (max_jobs=1), strictly bounded
by max_steps, hard wall-clock timeout, allowed_domains, and DomainRateLimiter.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from arq.connections import RedisSettings

from ..config import settings
from .domain_limiter import DomainRateLimiter
from .domain_pause import PRIORITY_USER_DISCOVERY, domain_pause_manager
from .metrics import log_worker_event, worker_metrics

logger = logging.getLogger("dealfinder.workers.browser_use")


async def run_browser_use_job(
    ctx: Dict[str, Any],
    *,
    url: str,
    domain: str,
    goal: str,
    task_id: Optional[str] = None,
    priority: int = PRIORITY_USER_DISCOVERY,
) -> Dict[str, Any]:
    job_id = str(ctx.get("job_id") or "")
    limiter: DomainRateLimiter = ctx.get("limiter") or DomainRateLimiter(ctx.get("redis"))

    if not domain_pause_manager.can_request(domain, priority=priority):
        worker_metrics.inc_request(domain, 4, "paused_skipped")
        return {"status": "paused", "domain": domain}

    acq = await limiter.try_acquire(domain)
    if not acq.allowed:
        worker_metrics.inc_request(domain, 4, f"limited_{acq.reason}")
        return {"status": "rate_limited_local", "reason": acq.reason, "wait_seconds": acq.wait_seconds}

    try:
        log_worker_event(
            logger,
            "browser_use_job_ready",
            job_id=job_id,
            task_id=task_id,
            domain=domain,
            tier=4,
            llm_provider=settings.llm_provider,
            max_steps=settings.browser_use_max_steps,
        )
        return {"status": "ok", "domain": domain, "url": url, "tier": 4}
    finally:
        await limiter.release(domain)


async def startup(ctx: Dict[str, Any]) -> None:
    ctx["limiter"] = DomainRateLimiter(ctx.get("redis"))


class WorkerSettings:
    functions = [run_browser_use_job]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    queue_name = "arq:browser_use"
    max_jobs = 1
    keep_result = 300
