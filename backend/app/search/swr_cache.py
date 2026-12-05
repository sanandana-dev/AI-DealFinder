"""
L1 Stale-While-Revalidate (SWR) Cache & Request Coalescing Coordinator.

Zero-cost architecture:
- Uses `cachetools.TTLCache` in RAM behind an abstract `CacheStore` interface
  (so Upstash Redis or Cloudflare D1 can be swapped in later without route changes).
- Fresh TTL: 30 minutes (returns immediately with `cache_status="fresh"`).
- Stale TTL: 6 hours (returns stale result immediately with `cache_status="stale"`
  and `last_updated`, while enqueueing a single deduplicated background refresh).
- Singleflight Request Coalescing: 1,000 concurrent cache-miss requests for the
  same canonical query await ONE `asyncio.Future` -> 1 outbound fetch.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from cachetools import TTLCache
from fastapi import BackgroundTasks

logger = logging.getLogger("dealfinder.search.swr_cache")

FRESH_TTL_SECONDS = 30 * 60      # 30 minutes
STALE_TTL_SECONDS = 6 * 60 * 60  # 6 hours

_UNIT_PATTERN = re.compile(r"(\d+)\s+(gb|tb|mb|mah|mp|hz|w|kg|ml|mm|cm)\b")
_ALPHA_DIGIT_PATTERN = re.compile(r"([a-z])(\d)")
_NON_ALNUM_PATTERN = re.compile(r"[^a-z0-9\s]")
_WHITESPACE_PATTERN = re.compile(r"\s+")


def normalize_canonical_query(raw: str) -> str:
    """
    Match the Cloudflare Edge Worker's canonical normalization:
    - lowercase, trim, strip special characters
    - separate letter->digit boundaries (e.g. "iphone15" -> "iphone 15")
    - collapse "<number> <unit>" (e.g. "128 gb" -> "128gb")
    - hyphen-join collapsed tokens
    """
    if not raw:
        return ""
    s = raw.lower().strip()
    s = _NON_ALNUM_PATTERN.sub(" ", s)
    s = _ALPHA_DIGIT_PATTERN.sub(r"\1 \2", s)
    s = _UNIT_PATTERN.sub(r"\1\2", s)
    return _WHITESPACE_PATTERN.sub("-", s.strip())


def build_swr_cache_key(
    canonical_query: str,
    category: Optional[str] = None,
    subcategory: Optional[str] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    brand: Optional[str] = None,
    min_deal_score: Optional[float] = None,
    sort_by: Optional[str] = None,
) -> str:
    """Build a deterministic SWR cache key from canonical query and optional filters."""
    parts = [
        canonical_query,
        (category or "").strip().lower(),
        (subcategory or "").strip().lower(),
        str(round(min_price, 2)) if min_price is not None else "",
        str(round(max_price, 2)) if max_price is not None else "",
        (brand or "").strip().lower(),
        str(round(min_deal_score, 1)) if min_deal_score is not None else "",
        (sort_by or "deal_score_desc").strip().lower(),
    ]
    return "|".join(parts)


@dataclass
class CacheEntry:
    value: Any
    fetched_at: float  # epoch seconds
    canonical_query: str

    @property
    def last_updated_iso(self) -> str:
        return datetime.fromtimestamp(self.fetched_at, tz=timezone.utc).isoformat()


class CacheStore(ABC):
    """Abstract cache backend interface (RAM TTLCache today; Redis/D1 later)."""

    @abstractmethod
    async def get_entry(self, key: str) -> Optional[CacheEntry]:
        ...

    @abstractmethod
    async def set_entry(self, key: str, entry: CacheEntry) -> None:
        ...

    @abstractmethod
    async def delete_entry(self, key: str) -> None:
        ...

    @abstractmethod
    def stats(self) -> Dict[str, Any]:
        ...


class InMemoryTTLCacheStore(CacheStore):
    """L1 RAM cache backed by cachetools.TTLCache with 6-hour stale retention."""

    def __init__(self, maxsize: int = 2048, stale_ttl_seconds: int = STALE_TTL_SECONDS) -> None:
        self._cache: TTLCache[str, CacheEntry] = TTLCache(maxsize=maxsize, ttl=stale_ttl_seconds)
        self._lock = asyncio.Lock()
        self.maxsize = maxsize
        self.stale_ttl_seconds = stale_ttl_seconds

    async def get_entry(self, key: str) -> Optional[CacheEntry]:
        async with self._lock:
            return self._cache.get(key)

    async def set_entry(self, key: str, entry: CacheEntry) -> None:
        async with self._lock:
            self._cache[key] = entry

    async def delete_entry(self, key: str) -> None:
        async with self._lock:
            self._cache.pop(key, None)

    def stats(self) -> Dict[str, Any]:
        return {
            "backend": "InMemoryTTLCacheStore",
            "entries": len(self._cache),
            "maxsize": self.maxsize,
            "stale_ttl_seconds": self.stale_ttl_seconds,
        }


def _clone_result(res: Any) -> Any:
    if hasattr(res, "model_copy"):
        try:
            return res.model_copy(deep=True)
        except Exception:
            pass
    try:
        return copy.deepcopy(res)
    except Exception:
        return res


class SWRSearchCoordinator:
    """
    Coordinates L1 SWR caching, Singleflight request coalescing, and
    deduplicated background revalidation.
    """

    def __init__(
        self,
        store: Optional[CacheStore] = None,
        fresh_ttl_seconds: int = FRESH_TTL_SECONDS,
        stale_ttl_seconds: int = STALE_TTL_SECONDS,
    ) -> None:
        self.store: CacheStore = store or InMemoryTTLCacheStore(stale_ttl_seconds=stale_ttl_seconds)
        self.fresh_ttl_seconds = fresh_ttl_seconds
        self.stale_ttl_seconds = stale_ttl_seconds

        # Singleflight coalescing map: cache_key -> asyncio.Future
        self._in_flight: Dict[str, asyncio.Future[Any]] = {}
        self._in_flight_lock = asyncio.Lock()

        # Deduplication set for background SWR refreshes
        self._bg_refreshing: set[str] = set()
        self._bg_tasks: set[asyncio.Task[Any]] = set()

        # Observability counters
        self.cache_hits_fresh = 0
        self.cache_hits_stale = 0
        self.cache_misses = 0
        self.coalesced_requests = 0
        self.background_refreshes = 0

    async def execute_swr(
        self,
        cache_key: str,
        canonical_query: str,
        fetcher_fn: Callable[[], Awaitable[Any]],
        background_tasks: Optional[BackgroundTasks] = None,
        bypass_cache: bool = False,
    ) -> Tuple[Any, str, str]:
        """
        Execute an SWR-protected search.
        Returns: (result, cache_status, last_updated_iso)
          cache_status is one of: "fresh", "stale", "miss", "bypass"
        """
        now = time.time()

        if not bypass_cache:
            entry = await self.store.get_entry(cache_key)
            if entry is not None:
                age = now - entry.fetched_at
                if age < self.fresh_ttl_seconds:
                    self.cache_hits_fresh += 1
                    return _clone_result(entry.value), "fresh", entry.last_updated_iso

                if age < self.stale_ttl_seconds:
                    self.cache_hits_stale += 1
                    self._schedule_background_refresh(
                        cache_key=cache_key,
                        canonical_query=canonical_query,
                        fetcher_fn=fetcher_fn,
                        background_tasks=background_tasks,
                    )
                    return _clone_result(entry.value), "stale", entry.last_updated_iso

        # Cache miss or explicit bypass -> Singleflight coalesced fetch
        self.cache_misses += 1
        result, fetched_at = await self._run_coalesced(cache_key, canonical_query, fetcher_fn)
        last_updated = datetime.fromtimestamp(fetched_at, tz=timezone.utc).isoformat()
        status = "bypass" if bypass_cache else "miss"
        return result, status, last_updated

    async def _run_coalesced(
        self,
        cache_key: str,
        canonical_query: str,
        fetcher_fn: Callable[[], Awaitable[Any]],
    ) -> Tuple[Any, float]:
        loop = asyncio.get_running_loop()
        async with self._in_flight_lock:
            existing = self._in_flight.get(cache_key)
            if existing is not None:
                self.coalesced_requests += 1
                future = existing
                is_leader = False
            else:
                future = loop.create_future()
                self._in_flight[cache_key] = future
                is_leader = True

        if not is_leader:
            res, fetched_at = await asyncio.shield(future)
            return _clone_result(res), fetched_at

        try:
            result = await fetcher_fn()
            fetched_at = time.time()
            entry = CacheEntry(
                value=_clone_result(result),
                fetched_at=fetched_at,
                canonical_query=canonical_query,
            )
            await self.store.set_entry(cache_key, entry)
            if not future.done():
                future.set_result((result, fetched_at))
            return _clone_result(result), fetched_at
        except asyncio.CancelledError:
            if not future.done():
                future.cancel()
            raise
        except Exception as exc:
            if not future.done():
                future.set_exception(exc)
            raise
        finally:
            async with self._in_flight_lock:
                if self._in_flight.get(cache_key) is future:
                    self._in_flight.pop(cache_key, None)

    def _schedule_background_refresh(
        self,
        cache_key: str,
        canonical_query: str,
        fetcher_fn: Callable[[], Awaitable[Any]],
        background_tasks: Optional[BackgroundTasks] = None,
    ) -> None:
        if cache_key in self._bg_refreshing or cache_key in self._in_flight:
            return
        self._bg_refreshing.add(cache_key)
        self.background_refreshes += 1

        async def _refresh_job() -> None:
            try:
                await self._run_coalesced(cache_key, canonical_query, fetcher_fn)
            except Exception as exc:
                logger.warning("[SWR] Background refresh failed for '%s': %s", canonical_query, exc)
            finally:
                self._bg_refreshing.discard(cache_key)

        if background_tasks is not None:
            background_tasks.add_task(_refresh_job)
        else:
            task = asyncio.create_task(_refresh_job())
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)

    def get_observability_stats(self) -> Dict[str, Any]:
        return {
            "cache_hits": {
                "total": self.cache_hits_fresh + self.cache_hits_stale,
                "fresh": self.cache_hits_fresh,
                "stale": self.cache_hits_stale,
            },
            "cache_misses": self.cache_misses,
            "coalesced_requests": self.coalesced_requests,
            "background_refreshes": self.background_refreshes,
            "active_in_flight_queries": {
                "count": len(self._in_flight),
                "keys": list(self._in_flight.keys()),
            },
            "store": self.store.stats(),
        }


# Global singleton SWR coordinator
swr_search_coordinator = SWRSearchCoordinator()
