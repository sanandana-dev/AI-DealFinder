"""
Single-Flight Request Coalescer.

Prevents thundering herd problems when multiple concurrent requests search
for the exact same query/key simultaneously. Subsequent callers await
the existing in-flight asyncio.Future instead of initiating duplicate
external scraper tasks.
"""
from __future__ import annotations

import asyncio
import copy
import logging
from typing import Any, Callable, Coroutine, Dict

logger = logging.getLogger("dealfinder.search.single_flight")


def _safe_isolate_result(res: Any) -> Any:
    """Return an isolated copy of the result so concurrent callers don't mutate shared state."""
    if hasattr(res, "model_copy"):
        try:
            return res.model_copy(deep=True)
        except Exception:
            pass
    try:
        return copy.deepcopy(res)
    except Exception:
        return res


class SingleFlight:
    """
    Coalesces concurrent calls to an asynchronous operation so that only one
    execution happens for a given key, and all concurrent callers share the result.
    """

    def __init__(self) -> None:
        self._active: Dict[str, asyncio.Future[Any]] = {}
        self._lock = asyncio.Lock()

    async def execute(
        self,
        key: str,
        coro_fn: Callable[..., Coroutine[Any, Any, Any]],
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """
        Execute coro_fn(*args, **kwargs) keyed by `key`. If `key` is already
        in-flight, wait for and return the result of the ongoing invocation.
        """
        loop = asyncio.get_running_loop()

        async with self._lock:
            if key in self._active:
                logger.debug(f"[SingleFlight] Coalescing request for key='{key}' onto active future.")
                future = self._active[key]
                # Release lock while awaiting in-flight task
                wait_for_existing = True
            else:
                future = loop.create_future()
                self._active[key] = future
                wait_for_existing = False

        if wait_for_existing:
            try:
                res = await asyncio.shield(future)
                return _safe_isolate_result(res)
            except asyncio.CancelledError:
                logger.debug(f"[SingleFlight] Follower cancelled waiting for key='{key}'")
                raise

        # We are the leader for this key
        try:
            result = await coro_fn(*args, **kwargs)
            if not future.done():
                future.set_result(result)
            return _safe_isolate_result(result)
        except asyncio.CancelledError:
            logger.debug(f"[SingleFlight] Leader cancelled for key='{key}'")
            if not future.done():
                future.cancel()
            raise
        except Exception as exc:
            if not future.done():
                future.set_exception(exc)
            raise
        finally:
            async with self._lock:
                if self._active.get(key) is future:
                    self._active.pop(key, None)

    @property
    def active_count(self) -> int:
        return len(self._active)


# Global singleton instance
single_flight_coalescer = SingleFlight()
