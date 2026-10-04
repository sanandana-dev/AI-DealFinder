"""
Safe caching layer with Single-Flight deduplication for DealFinder AI Shopping Assistant.
Shared cache is strictly for non-personalized requests.
Personalized requests (conversation history, watchlist, user preferences) bypass shared cache.
Zero PII in cache keys or cached payloads.
Cache hits do not consume plan quota.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import OrderedDict
from typing import Any, Callable, Coroutine, Dict, List, Optional, Tuple

from ..config import settings
from ..query_parser import parse_query

logger = logging.getLogger("dealfinder.ai.cache")

PROMPT_VERSION = "v1"


def is_personalized(
    conversation_history: Optional[List[Dict[str, str]]] = None,
    user_preferences: Optional[Dict[str, Any]] = None,
    watchlist_context: Optional[List[Any]] = None,
) -> bool:
    """
    Explicitly defines what counts as a personalized request.
    If conversation history is present, or user preferences/watchlist are provided,
    the request is strictly personalized and MUST bypass the shared cache.
    """
    if conversation_history and len(conversation_history) > 0:
        return True
    if user_preferences and len(user_preferences) > 0:
        return True
    if watchlist_context and len(watchlist_context) > 0:
        return True
    return False


def compute_data_snapshot_token(candidates: List[Dict[str, Any]]) -> str:
    """
    Creates a deterministic hash of candidate IDs and their current prices/availability.
    Ensures that if prices update in the catalog, the cache key immediately changes.
    """
    items = []
    for c in candidates:
        items.append(f"{c.get('id')}:{c.get('price')}:{c.get('availability')}")
    raw = "|".join(sorted(items))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def generate_cache_key(
    query: str,
    candidates: List[Dict[str, Any]],
    route: str = "llm",
) -> str:
    """
    Generates a secure, deterministic cache key.
    Key = sha256(normalized intent + data snapshot token + prompt_version + route).
    NO user ID, email, or PII is ever used.
    """
    parsed = parse_query(query)
    # Normalized intent components
    intent_parts = [
        str(parsed.category or ""),
        str(parsed.subcategory or ""),
        str(parsed.product_type or ""),
        str(parsed.brand or ""),
        f"budget:{parsed.min_price}-{parsed.max_price}",
        str(parsed.clean_query or query).strip().lower(),
    ]
    normalized_intent = "|".join(intent_parts)
    snapshot_token = compute_data_snapshot_token(candidates)

    raw_composite = f"{normalized_intent}|{snapshot_token}|{PROMPT_VERSION}|{route}"
    return hashlib.sha256(raw_composite.encode("utf-8")).hexdigest()


class SafeAICache:
    """
    In-memory LRU cache backed by SQLite ai_cache table with single-flight request coalescing.
    """

    def __init__(self, max_lru_size: int = 500) -> None:
        self.max_lru_size = max_lru_size
        self._memory_cache: OrderedDict[str, Dict[str, Any]] = OrderedDict()
        self._lock = asyncio.Lock()
        self._single_flight: Dict[str, asyncio.Future] = {}

    async def get(self, key: str) -> Optional[Dict[str, Any]]:
        """Look up key in in-memory LRU then SQLite."""
        now = time.time()
        ttl = getattr(settings, "ai_cache_ttl_seconds", 300)

        # 1. Memory check
        async with self._lock:
            if key in self._memory_cache:
                entry = self._memory_cache[key]
                if now - entry["timestamp"] <= ttl:
                    self._memory_cache.move_to_end(key)
                    logger.debug("[AICache] In-memory HIT for key %s", key[:8])
                    return entry["data"]
                else:
                    del self._memory_cache[key]

        # 2. SQLite check (non-blocking thread)
        try:
            from .. import db
            cached_val = await asyncio.to_thread(db.get_ai_db_cache, key)
            if cached_val:
                async with self._lock:
                    self._memory_cache[key] = {"data": cached_val, "timestamp": now}
                    if len(self._memory_cache) > self.max_lru_size:
                        self._memory_cache.popitem(last=False)
                logger.debug("[AICache] SQLite HIT for key %s", key[:8])
                return cached_val
        except Exception as exc:
            logger.warning("[AICache] Error reading DB cache: %s", exc)

        return None

    async def set(self, key: str, data: Dict[str, Any]) -> None:
        """Store response in LRU and persist to SQLite asynchronously."""
        now = time.time()
        ttl = getattr(settings, "ai_cache_ttl_seconds", 300)

        # 1. Memory store
        async with self._lock:
            self._memory_cache[key] = {"data": data, "timestamp": now}
            self._memory_cache.move_to_end(key)
            if len(self._memory_cache) > self.max_lru_size:
                self._memory_cache.popitem(last=False)

        # 2. SQLite store (non-blocking thread)
        try:
            from .. import db
            await asyncio.to_thread(db.set_ai_db_cache, key, data, ttl)
        except Exception as exc:
            logger.warning("[AICache] Error saving to DB cache: %s", exc)

    async def _get_db_cache(self, key: str) -> Optional[Dict[str, Any]]:
        now = time.time()
        try:
            from .. import db
            cached_val = await asyncio.to_thread(db.get_ai_db_cache, key)
            if cached_val:
                async with self._lock:
                    self._memory_cache[key] = {"data": cached_val, "timestamp": now}
                    if len(self._memory_cache) > self.max_lru_size:
                        self._memory_cache.popitem(last=False)
                logger.debug("[AICache] SQLite HIT for key %s", key[:8])
                return cached_val
        except Exception as exc:
            logger.warning("[AICache] Error reading DB cache: %s", exc)
        return None

    async def single_flight_execute(
        self,
        key: str,
        coro_func: Callable[[], Coroutine[Any, Any, Dict[str, Any]]],
    ) -> Tuple[Dict[str, Any], bool]:
        """
        Coalesces concurrent identical requests into ONE in-flight execution.
        Returns (result, was_cache_hit).
        """
        leader = False
        async with self._lock:
            # 1. Fast in-memory check
            now = time.time()
            ttl = getattr(settings, "ai_cache_ttl_seconds", 300)
            if key in self._memory_cache:
                entry = self._memory_cache[key]
                if now - entry["timestamp"] <= ttl:
                    self._memory_cache.move_to_end(key)
                    return entry["data"], True
                else:
                    del self._memory_cache[key]

            # 2. Single-flight registration
            if key in self._single_flight:
                fut = self._single_flight[key]
            else:
                loop = asyncio.get_running_loop()
                fut = loop.create_future()
                # Ensure exception is always marked as retrieved even if GC runs before await
                fut.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
                self._single_flight[key] = fut
                leader = True

        if not leader:
            # Wait for the single leader to complete the provider request
            logger.info("[SingleFlight] Joining in-flight execution for key %s", key[:8] if key else "empty")
            result = await fut
            return result, True

        # Leader checks DB cache before executing provider
        try:
            db_cached = await self._get_db_cache(key)
            if db_cached is not None:
                if not fut.done():
                    fut.set_result(db_cached)
                return db_cached, True

            result = await coro_func()
            await self.set(key, result)
            if not fut.done():
                fut.set_result(result)
            return result, False
        except BaseException as exc:
            if not fut.done():
                fut.set_exception(exc)
            # Retrieve locally on leader so asyncio runtime never flags unretrieved exception
            try:
                fut.exception()
            except Exception:
                pass
            raise
        finally:
            async with self._lock:
                self._single_flight.pop(key, None)


# Global singleton cache instance
ai_cache = SafeAICache()
