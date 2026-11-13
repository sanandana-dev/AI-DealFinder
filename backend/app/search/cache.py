"""
In-Memory Search Cache with sliding TTL, dual fresh/stale tiers, and LRU expiration.
"""
from __future__ import annotations

import asyncio
import hashlib
import time
from collections import OrderedDict
from typing import Any, Dict, Optional, Tuple


class SearchCache:
    """
    Thread-safe / async-safe in-memory LRU cache with dual-tier TTL:
    - Fresh TTL (default 15m): Serves instant cache hits.
    - Stale TTL (default 1h): Serves graceful fallback if upstream retailers fail or rate limit.
    """

    def __init__(self, maxsize: int = 1000, default_ttl_seconds: int = 900, default_stale_seconds: int = 3600) -> None:
        self.maxsize = maxsize
        self.default_ttl = default_ttl_seconds
        self.default_stale_ttl = default_stale_seconds
        # Maps key -> (value, fresh_expiry, stale_expiry)
        self._cache: OrderedDict[str, Tuple[Any, float, float]] = OrderedDict()
        self._lock = asyncio.Lock()

    @staticmethod
    def build_key(
        query: str,
        primary_category: Optional[str] = None,
        subcategory: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        brand: Optional[str] = None,
        min_deal_score: Optional[float] = None,
        sort_by: Optional[str] = None,
    ) -> str:
        """
        Generate deterministic cache key with query normalization and filter parameters.
        """
        q_norm = " ".join(query.strip().lower().split())
        p_cat = (primary_category or "").strip().lower()
        sub = (subcategory or "").strip().lower()
        min_p = str(round(min_price, 2)) if min_price is not None else ""
        max_p = str(round(max_price, 2)) if max_price is not None else ""
        b = (brand or "").strip().lower()
        score = str(round(min_deal_score, 1)) if min_deal_score is not None else ""
        sort = (sort_by or "").strip().lower()
        raw = f"{q_norm}|{p_cat}|{sub}|{min_p}|{max_p}|{b}|{score}|{sort}"
        return hashlib.md5(raw.encode("utf-8")).hexdigest()

    async def get(self, key: str) -> Optional[Any]:
        """Return value if fresh; if stale or expired return None."""
        async with self._lock:
            if key not in self._cache:
                return None
            val, fresh_expiry, stale_expiry = self._cache[key]
            now = time.time()
            if now > stale_expiry:
                del self._cache[key]
                return None
            if now > fresh_expiry:
                return None
            # Move to end (most recently used)
            self._cache.move_to_end(key)
            return val

    async def get_stale(self, key: str) -> Optional[Any]:
        """Return value if within stale TTL window, even if fresh TTL expired."""
        async with self._lock:
            if key not in self._cache:
                return None
            val, fresh_expiry, stale_expiry = self._cache[key]
            now = time.time()
            if now > stale_expiry:
                del self._cache[key]
                return None
            self._cache.move_to_end(key)
            return val

    async def set(
        self,
        key: str,
        value: Any,
        ttl_seconds: Optional[int] = None,
        stale_ttl_seconds: Optional[int] = None,
    ) -> None:
        """Store value with both fresh and stale expiration timestamps."""
        fresh_ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl
        stale_ttl = stale_ttl_seconds if stale_ttl_seconds is not None else max(fresh_ttl * 4, self.default_stale_ttl)
        now = time.time()
        fresh_expiry = now + fresh_ttl
        stale_expiry = now + stale_ttl

        async with self._lock:
            if key in self._cache:
                del self._cache[key]
            elif len(self._cache) >= self.maxsize:
                # Evict least recently used (first item)
                self._cache.popitem(last=False)
            self._cache[key] = (value, fresh_expiry, stale_expiry)

    async def clear(self) -> None:
        async with self._lock:
            self._cache.clear()

    async def size(self) -> int:
        async with self._lock:
            return len(self._cache)


# Global search cache instance (15 min fresh TTL, 1 hour stale TTL)
search_lru_cache = SearchCache(maxsize=1000, default_ttl_seconds=900, default_stale_seconds=3600)
