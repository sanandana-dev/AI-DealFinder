"""
Per-Domain Concurrency, Interval + Jitter, and Daily Budget Limiter.

Uses an atomic Redis Lua script in production so all worker processes share
one authoritative rate limit per domain, with a deterministic in-process
fallback for offline unit tests.
"""
from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

# Atomic Redis Lua script:
# KEYS[1] = active_concurrency_key
# KEYS[2] = next_allowed_ms_key
# KEYS[3] = daily_budget_key
# ARGV[1] = now_ms
# ARGV[2] = max_concurrency
# ARGV[3] = interval_with_jitter_ms
# ARGV[4] = daily_budget
# ARGV[5] = concurrency_ttl_ms
# Returns: {allowed (1|0), wait_ms, reason_code (0=ok, 1=concurrency, 2=interval, 3=budget)}
_LUA_ACQUIRE = """
local now_ms = tonumber(ARGV[1])
local max_conc = tonumber(ARGV[2])
local interval_ms = tonumber(ARGV[3])
local daily_budget = tonumber(ARGV[4])
local conc_ttl_ms = tonumber(ARGV[5])

local cur_budget = tonumber(redis.call('GET', KEYS[3]) or '0')
if cur_budget >= daily_budget then
  return {0, 0, 3}
end

local cur_conc = tonumber(redis.call('GET', KEYS[1]) or '0')
if cur_conc >= max_conc then
  return {0, 250, 1}
end

local next_ms = tonumber(redis.call('GET', KEYS[2]) or '0')
if next_ms > now_ms then
  return {0, next_ms - now_ms, 2}
end

redis.call('INCR', KEYS[1])
redis.call('PEXPIRE', KEYS[1], conc_ttl_ms)
redis.call('SET', KEYS[2], tostring(now_ms + interval_ms), 'PX', math.max(interval_ms * 2, 60000))
local new_budget = redis.call('INCR', KEYS[3])
if new_budget == 1 then
  redis.call('EXPIRE', KEYS[3], 86400)
end
return {1, 0, 0}
"""


@dataclass(frozen=True)
class DomainLimitConfig:
    max_concurrency: int = 1
    min_interval_seconds: float = 3.0
    jitter_ratio: float = 0.25
    daily_budget: int = 500


@dataclass
class AcquireResult:
    allowed: bool
    wait_seconds: float = 0.0
    reason: str = "ok"  # ok | concurrency | interval | daily_budget


class DomainRateLimiter:
    """Per-domain atomic rate limiter backed by Redis Lua (with local fallback)."""

    def __init__(self, redis_client: Optional[Any] = None, default_config: Optional[DomainLimitConfig] = None) -> None:
        self._redis = redis_client
        self.default_config = default_config or DomainLimitConfig()
        self._domain_configs: Dict[str, DomainLimitConfig] = {}

        # In-process fallback state
        self._lock = asyncio.Lock()
        self._conc: Dict[str, int] = {}
        self._next_at: Dict[str, float] = {}
        self._daily_counts: Dict[str, tuple[str, int]] = {}

    def configure_domain(self, domain: str, cfg: DomainLimitConfig) -> None:
        self._domain_configs[domain.lower()] = cfg

    def get_config(self, domain: str) -> DomainLimitConfig:
        return self._domain_configs.get(domain.lower(), self.default_config)

    def _interval_with_jitter_ms(self, cfg: DomainLimitConfig) -> int:
        jitter = 1.0 + random.uniform(-cfg.jitter_ratio, cfg.jitter_ratio)
        return max(100, int(cfg.min_interval_seconds * 1000 * jitter))

    async def try_acquire(self, domain: str, now: Optional[float] = None) -> AcquireResult:
        d = domain.lower()
        cfg = self.get_config(d)
        t = now if now is not None else time.time()

        if self._redis is not None:
            day_str = time.strftime("%Y-%m-%d", time.gmtime(t))
            keys = [f"df:lim:conc:{d}", f"df:lim:next:{d}", f"df:lim:budget:{d}:{day_str}"]
            args = [
                int(t * 1000),
                cfg.max_concurrency,
                self._interval_with_jitter_ms(cfg),
                cfg.daily_budget,
                30_000,
            ]
            res = await self._redis.eval(_LUA_ACQUIRE, 3, *keys, *args)
            allowed = int(res[0]) == 1
            wait_s = max(0.0, int(res[1]) / 1000.0)
            reason_map = {0: "ok", 1: "concurrency", 2: "interval", 3: "daily_budget"}
            return AcquireResult(allowed=allowed, wait_seconds=wait_s, reason=reason_map.get(int(res[2]), "ok"))

        async with self._lock:
            day_str = time.strftime("%Y-%m-%d", time.gmtime(t))
            cur_day, cur_count = self._daily_counts.get(d, (day_str, 0))
            if cur_day != day_str:
                cur_count = 0

            if cur_count >= cfg.daily_budget:
                return AcquireResult(allowed=False, wait_seconds=0.0, reason="daily_budget")

            cur_conc = self._conc.get(d, 0)
            if cur_conc >= cfg.max_concurrency:
                return AcquireResult(allowed=False, wait_seconds=0.25, reason="concurrency")

            next_at = self._next_at.get(d, 0.0)
            if next_at > t:
                return AcquireResult(allowed=False, wait_seconds=round(next_at - t, 3), reason="interval")

            self._conc[d] = cur_conc + 1
            self._next_at[d] = t + (self._interval_with_jitter_ms(cfg) / 1000.0)
            self._daily_counts[d] = (day_str, cur_count + 1)
            return AcquireResult(allowed=True, wait_seconds=0.0, reason="ok")

    async def release(self, domain: str) -> None:
        d = domain.lower()
        if self._redis is not None:
            key = f"df:lim:conc:{d}"
            val = await self._redis.decr(key)
            if int(val) < 0:
                await self._redis.set(key, 0, ex=60)
            return

        async with self._lock:
            cur = self._conc.get(d, 0)
            self._conc[d] = max(0, cur - 1)
