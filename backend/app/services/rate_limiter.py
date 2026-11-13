"""
Domain-specific rate limiting using asynchronous token bucket algorithms.

Protects upstream retailer endpoints from excessive request rates while
maximizing throughput within safe operational envelopes.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict, Optional, Tuple

logger = logging.getLogger("dealfinder.services.rate_limiter")

# Default rates: (rate_per_second, capacity)
DEFAULT_DOMAIN_RATES: Dict[str, Tuple[float, float]] = {
    "amazon": (1.0, 1.0),
    "flipkart": (2.0, 2.0),
    "croma": (1.0, 1.0),
    "tatacliq": (1.0, 1.0),
    "tata cliq": (1.0, 1.0),
    "ajio": (0.5, 1.0),
    "reliance digital": (1.0, 1.0),
    "reliance_digital": (1.0, 1.0),
    "snapdeal": (2.0, 2.0),
}


class TokenBucket:
    """Async token bucket for smooth request throttling."""

    def __init__(self, rate_per_second: float, capacity: float):
        self.rate = rate_per_second
        self.capacity = capacity
        self.tokens = capacity
        self.last_update = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: float = 1.0) -> None:
        """Wait until enough tokens are available, then consume them."""
        while True:
            async with self._lock:
                now = time.monotonic()
                elapsed = now - self.last_update
                self.last_update = now

                # Replenish tokens based on elapsed time
                self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)

                if self.tokens >= tokens:
                    self.tokens -= tokens
                    return

                # Calculate required sleep duration to accumulate needed tokens
                needed = tokens - self.tokens
                wait_seconds = needed / self.rate

            # Sleep outside the lock so other tasks aren't blocked from checking
            await asyncio.sleep(wait_seconds)


class DomainRateLimiter:
    """Manages token buckets for each retailer domain."""

    def __init__(self, custom_rates: Optional[Dict[str, Tuple[float, float]]] = None):
        self._rates = dict(DEFAULT_DOMAIN_RATES)
        if custom_rates:
            self._rates.update({k.lower(): v for k, v in custom_rates.items()})
        self._buckets: Dict[str, TokenBucket] = {}
        self._lock = asyncio.Lock()

    def _normalize_key(self, retailer_or_domain: str) -> str:
        k = retailer_or_domain.lower().replace("-", " ").replace("_", " ").strip()
        for known in ("amazon", "flipkart", "croma", "tatacliq", "tata cliq", "ajio", "reliance", "snapdeal"):
            if known in k:
                return known.replace(" ", "_")
        return k

    async def get_bucket(self, retailer_or_domain: str) -> TokenBucket:
        norm_key = self._normalize_key(retailer_or_domain)
        async with self._lock:
            if norm_key not in self._buckets:
                rate, capacity = self._rates.get(norm_key, (1.0, 1.0))
                self._buckets[norm_key] = TokenBucket(rate_per_second=rate, capacity=capacity)
            return self._buckets[norm_key]

    async def acquire(self, retailer_or_domain: str, tokens: float = 1.0) -> None:
        bucket = await self.get_bucket(retailer_or_domain)
        await bucket.acquire(tokens=tokens)


# Global singleton instance
domain_rate_limiter = DomainRateLimiter()
