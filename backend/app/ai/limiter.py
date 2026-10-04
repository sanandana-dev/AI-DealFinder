"""
Rate limiting and Plan Quota enforcement for DealFinder AI Shopping Assistant.
Configurable via environment variables (AI_PRO_DAILY_LIMIT, etc.).
FREE users are locked at the capability layer; this module manages PRO and ULTRA tiers.
"""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Tuple

from ..config import settings
from .. import db


class QuotaExceededException(Exception):
    def __init__(self, message: str = "AI quota exceeded", reset_at: Optional[str] = None) -> None:
        super().__init__(message)
        self.message = message
        self.reset_at = reset_at or (datetime.now(timezone.utc) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()


class RateLimitExceededException(Exception):
    def __init__(self, message: str = "Rate limit exceeded (per minute cap)", retry_after: int = 60) -> None:
        super().__init__(message)
        self.message = message
        self.retry_after = retry_after


class PlanRateLimiter:
    """
    Enforces per-minute sliding window rate limits (in-memory)
    and daily quotas (SQLite ai_usage table).
    """

    def __init__(self) -> None:
        # user_id -> list of float timestamps for the current minute
        self._minute_buckets: Dict[str, List[float]] = defaultdict(list)
        self._lock = asyncio.Lock()

    def get_limits_for_plan(self, plan: str) -> Tuple[int, int]:
        """Returns (daily_limit, per_minute_limit)."""
        norm_plan = (plan or "").lower().strip()
        if norm_plan == "ultra":
            daily = getattr(settings, "ai_ultra_daily_limit", 100)
            per_min = getattr(settings, "ai_ultra_per_minute", 20)
        elif norm_plan == "pro":
            daily = getattr(settings, "ai_pro_daily_limit", 30)
            per_min = getattr(settings, "ai_pro_per_minute", 10)
        else:
            daily = 0
            per_min = 0
        return daily, per_min

    async def check_and_consume_quota(self, user_id: str, plan: str) -> None:
        """
        Validates that the user has not exceeded their per-minute rate limit
        or their daily plan quota.
        Raises RateLimitExceededException or QuotaExceededException if exceeded.
        """
        daily_limit, per_min_limit = self.get_limits_for_plan(plan)
        now = time.time()

        # 1. In-memory per-minute sliding window check
        async with self._lock:
            timestamps = self._minute_buckets[user_id]
            # prune entries older than 60s
            cutoff = now - 60.0
            self._minute_buckets[user_id] = [ts for ts in timestamps if ts > cutoff]
            if len(self._minute_buckets[user_id]) >= per_min_limit:
                raise RateLimitExceededException(
                    message=f"Per-minute AI limit of {per_min_limit} requests reached for your {plan.upper()} plan.",
                    retry_after=max(1, int(60 - (now - self._minute_buckets[user_id][0]))),
                )
            self._minute_buckets[user_id].append(now)

        # 2. SQLite daily usage check
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        current_daily_count = await asyncio.to_thread(db.get_ai_daily_usage, user_id, today_str)

        if current_daily_count >= daily_limit:
            reset_at = (datetime.now(timezone.utc) + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            ).isoformat()
            raise QuotaExceededException(
                message=f"Daily AI limit of {daily_limit} requests reached for your {plan.upper()} plan.",
                reset_at=reset_at,
            )

    async def record_daily_consumption(self, user_id: str) -> int:
        """
        Atomically increments daily usage in the database.
        Called only when an LLM-route request actually consumes gateway/provider resources.
        """
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return await asyncio.to_thread(db.increment_ai_usage, user_id, today_str)


# Global singleton limiter instance
plan_limiter = PlanRateLimiter()
