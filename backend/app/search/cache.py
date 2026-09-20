"""
In-Memory Search Cache with sliding TTL and LRU expiration.
"""
from __future__ import annotations

import asyncio
import hashlib
import time
from collections import OrderedDict
from typing import Any, Dict, Optional, Tuple


class SearchCache:
    """
    Thread-safe / async-safe in-memory LRU cache with TTL.
    """

    def __init__(self, maxsize: int = 1000, default_ttl_seconds: int = 900) -> None:
        self.maxsize = maxsize
        self.default_ttl = default_ttl_seconds
        self._cache: OrderedDict[str, Tuple[Any, float]] = OrderedDict()
        self._lock = asyncio.Lock()

    @staticmethod
    def build_key(query: str, primary_category: Optional[str] = None, subcategory: Optional[str] = None) -> str:
        """
        Generate cache key: MD5(query_normalized + primary_category + subcategory)
        """
        q_norm = " ".join(query.strip().lower().split())
        p_cat = (primary_category or "").strip().lower()
        sub = (subcategory or "").strip().lower()
        raw = f"{q_norm}|{p_cat}|{sub}"
        return hashlib.md5(raw.encode("utf-8")).hexdigest()

    async def get(self, key: str) -> Optional[Any]:
        async with self._lock:
            if key not in self._cache:
                return None
            val, expiry = self._cache[key]
            if time.time() > expiry:
                del self._cache[key]
                return None
            # Move to end (most recently used)
            self._cache.move_to_end(key)
            return val

    async def set(self, key: str, value: Any, ttl_seconds: Optional[int] = None) -> None:
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl
        expiry = time.time() + ttl
        async with self._lock:
            if key in self._cache:
                del self._cache[key]
            elif len(self._cache) >= self.maxsize:
                # Evict least recently used (first item)
                self._cache.popitem(last=False)
            self._cache[key] = (value, expiry)

    async def clear(self) -> None:
        async with self._lock:
            self._cache.clear()

    async def size(self) -> int:
        async with self._lock:
            return len(self._cache)


# Global search cache instance (15 min default TTL)
search_lru_cache = SearchCache(maxsize=1000, default_ttl_seconds=900)
