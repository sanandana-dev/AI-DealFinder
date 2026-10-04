"""
Observability and Metrics tracking for DealFinder AI Shopping Assistant.
Maintains in-memory counters and persists request logs to SQLite (ai_request_log).
NEVER logs prompts, responses, or API keys.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ..config import settings
from .. import db

logger = logging.getLogger("dealfinder.ai.metrics")


@dataclass
class InflightLogEntry:
    timestamp: str
    user_id: str
    plan: str
    route: str
    provider: str
    status: str
    latency_ms: int
    queue_wait_ms: int
    cache_hit: bool
    fallback_count: int
    error_class: Optional[str] = None


class AIMetricsCollector:
    """
    In-memory metrics accumulator with asynchronous batched database logging.
    """

    def __init__(self) -> None:
        self.total_requests = 0
        self.success_count = 0
        self.failure_count = 0
        self.rejected_free_count = 0
        self.cache_hits = 0
        self.fallback_count = 0
        self.rate_limit_count = 0
        self.timeout_count = 0

        self.latencies: List[int] = []
        self.queue_waits: List[int] = []

        self.provider_usage: Dict[str, int] = defaultdict(int)
        self.plan_usage: Dict[str, int] = defaultdict(int)
        self.user_usage: Dict[str, int] = defaultdict(int)

        self._log_batch: List[InflightLogEntry] = []
        self._lock = asyncio.Lock()

    def reset(self) -> None:
        """Reset all in-memory metrics (used in test isolation)."""
        self.total_requests = 0
        self.success_count = 0
        self.failure_count = 0
        self.rejected_free_count = 0
        self.cache_hits = 0
        self.fallback_count = 0
        self.rate_limit_count = 0
        self.timeout_count = 0
        self.latencies.clear()
        self.queue_waits.clear()
        self.provider_usage.clear()
        self.plan_usage.clear()
        self.user_usage.clear()
        self._log_batch.clear()

    def record_rejected_free(self, user_id: str = "") -> None:
        """Increment metric when a FREE tier user attempts to access AI Assistant."""
        self.total_requests += 1
        self.rejected_free_count += 1
        self.plan_usage["free"] += 1
        if user_id:
            self.user_usage[user_id] += 1
        logger.info("[AIMetrics] Access rejected for FREE user: user_id=%s", user_id)

    async def record_request(
        self,
        user_id: str,
        plan: str,
        route: str,
        provider: str,
        status: str,
        latency_ms: int,
        queue_wait_ms: int,
        cache_hit: bool,
        fallback_count: int,
        error_class: Optional[str] = None,
    ) -> None:
        """
        Record completed AI request metrics and queue entry for batched DB log.
        Zero prompts, responses, or API keys are stored.
        """
        self.total_requests += 1
        self.plan_usage[plan] += 1
        self.user_usage[user_id] += 1

        if cache_hit:
            self.cache_hits += 1

        if status == "success":
            self.success_count += 1
            if provider:
                self.provider_usage[provider] += 1
        else:
            self.failure_count += 1
            if error_class == "ProviderRateLimited":
                self.rate_limit_count += 1
            elif error_class == "ProviderTimeout":
                self.timeout_count += 1

        self.fallback_count += fallback_count
        self.latencies.append(latency_ms)
        self.queue_waits.append(queue_wait_ms)

        # Keep rolling latency sample window to 1000 items
        if len(self.latencies) > 1000:
            self.latencies = self.latencies[-1000:]
        if len(self.queue_waits) > 1000:
            self.queue_waits = self.queue_waits[-1000:]

        now_iso = datetime.now(timezone.utc).isoformat()
        entry = InflightLogEntry(
            timestamp=now_iso,
            user_id=user_id,
            plan=plan,
            route=route,
            provider=provider or "none",
            status=status,
            latency_ms=latency_ms,
            queue_wait_ms=queue_wait_ms,
            cache_hit=cache_hit,
            fallback_count=fallback_count,
            error_class=error_class,
        )

        async with self._lock:
            self._log_batch.append(entry)
            if len(self._log_batch) >= 5:
                await self._flush_batch()

    async def _flush_batch(self) -> None:
        """Flushes in-memory log entries to SQLite in a worker thread."""
        if not self._log_batch:
            return
        batch = list(self._log_batch)
        self._log_batch.clear()

        def _do_write():
            for item in batch:
                try:
                    db.log_ai_request(
                        user_id=item.user_id,
                        plan=item.plan,
                        route=item.route,
                        provider=item.provider,
                        status=item.status,
                        latency_ms=item.latency_ms,
                        queue_wait_ms=item.queue_wait_ms,
                        cache_hit=item.cache_hit,
                        fallback_count=item.fallback_count,
                        error_class=item.error_class,
                    )
                except Exception as exc:
                    logger.warning("[AIMetrics] Error persisting request log: %s", exc)

        await asyncio.to_thread(_do_write)

    def get_summary(self) -> Dict[str, Any]:
        """Calculates p50, p95 and aggregates for the admin dashboard."""
        sorted_latencies = sorted(self.latencies) if self.latencies else [0]
        n = len(sorted_latencies)
        p50 = sorted_latencies[int(n * 0.50)] if n > 0 else 0
        p95 = sorted_latencies[min(int(n * 0.95), n - 1)] if n > 0 else 0

        avg_queue_wait = int(sum(self.queue_waits) / len(self.queue_waits)) if self.queue_waits else 0

        return {
            "total_requests": self.total_requests,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "rejected_free_count": self.rejected_free_count,
            "cache_hits": self.cache_hits,
            "cache_hit_rate": round(self.cache_hits / max(1, self.total_requests), 4),
            "fallback_count": self.fallback_count,
            "rate_limit_count": self.rate_limit_count,
            "timeout_count": self.timeout_count,
            "latency_p50_ms": p50,
            "latency_p95_ms": p95,
            "avg_queue_wait_ms": avg_queue_wait,
            "provider_distribution": dict(self.provider_usage),
            "plan_distribution": dict(self.plan_usage),
            "top_users": sorted(self.user_usage.items(), key=lambda x: x[1], reverse=True)[:10],
        }


# Global singleton collector
ai_metrics = AIMetricsCollector()
