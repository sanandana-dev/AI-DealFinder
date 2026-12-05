"""
RetailerGuard: Per-Retailer Async Rate Limiter & Circuit Breaker.

Zero-cost protection for outbound e-commerce requests:
1. Per-Retailer Rate Limiter: Enforces a minimum interval (default 2.5s) and
   concurrency limit (1 in-flight request at a time) per retailer domain so
   background refreshes drip out politely.
2. Circuit Breaker: Tracks consecutive failures per retailer (`403`, `429`,
   timeouts, or CAPTCHA detection). If a retailer hits 3 failures within
   2 minutes, its circuit trips OPEN for 20 minutes:
   - Live fetches for that retailer are skipped immediately.
   - Cached/stale results for that retailer and live results for all other
     healthy retailers continue to be served.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Deque, Dict, Optional
from urllib.parse import urlparse

logger = logging.getLogger("dealfinder.services.retailer_guard")

DEFAULT_MIN_INTERVAL_SECONDS = 2.5
DEFAULT_FAILURE_THRESHOLD = 3
DEFAULT_FAILURE_WINDOW_SECONDS = 120.0   # 2 minutes
DEFAULT_COOLDOWN_SECONDS = 20 * 60.0     # 20 minutes


def normalize_retailer_domain(host_or_url: str) -> str:
    """Extract canonical domain key (e.g. 'amazon.in', 'flipkart.com')."""
    raw = (host_or_url or "").strip().lower()
    if "://" in raw:
        raw = urlparse(raw).netloc.lower()
    if ":" in raw:
        raw = raw.split(":", 1)[0]
    if raw.startswith("www."):
        raw = raw[4:]
    return raw or "unknown"


@dataclass
class _RetailerState:
    semaphore: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(1))
    rate_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_request_at: float = 0.0
    failure_timestamps: Deque[float] = field(default_factory=deque)
    circuit_state: str = "CLOSED"  # CLOSED | OPEN | HALF_OPEN
    opened_at: Optional[float] = None
    open_until: Optional[float] = None
    last_error_reason: Optional[str] = None
    last_error_status: Optional[int] = None
    total_requests: int = 0
    total_blocked_by_circuit: int = 0
    total_failures: int = 0


class RetailerGuard:
    """
    Async per-retailer rate limiter + 3-in-2-min / 20-min-cooldown circuit breaker.
    """

    def __init__(
        self,
        min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        failure_window_seconds: float = DEFAULT_FAILURE_WINDOW_SECONDS,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
    ) -> None:
        self.min_interval_seconds = min_interval_seconds
        self.failure_threshold = failure_threshold
        self.failure_window_seconds = failure_window_seconds
        self.cooldown_seconds = cooldown_seconds
        self._states: Dict[str, _RetailerState] = {}

    def _get(self, domain: str) -> _RetailerState:
        key = normalize_retailer_domain(domain)
        if key not in self._states:
            self._states[key] = _RetailerState()
        return self._states[key]

    def allow_request(self, domain: str, now: Optional[float] = None) -> bool:
        """
        Return True if the retailer's circuit is CLOSED or cooldown has expired
        (transitions OPEN -> HALF_OPEN). Returns False when circuit is OPEN.
        """
        st = self._get(domain)
        t = now if now is not None else time.time()
        if st.circuit_state == "OPEN":
            if st.open_until is not None and t >= st.open_until:
                st.circuit_state = "HALF_OPEN"
                logger.info("[RetailerGuard] %s circuit transitioned OPEN -> HALF_OPEN", normalize_retailer_domain(domain))
                return True
            st.total_blocked_by_circuit += 1
            return False
        return True

    @asynccontextmanager
    async def throttle(self, domain: str) -> AsyncIterator[None]:
        """
        Enforce max 1 concurrent request and `min_interval_seconds` spacing
        per retailer domain.
        """
        st = self._get(domain)
        async with st.semaphore:
            async with st.rate_lock:
                now = time.monotonic()
                wait_for = self.min_interval_seconds - (now - st.last_request_at)
                if st.last_request_at > 0 and wait_for > 0:
                    await asyncio.sleep(wait_for)
                st.last_request_at = time.monotonic()
                st.total_requests += 1
            yield

    def record_success(self, domain: str) -> None:
        """Reset failure window and close circuit if HALF_OPEN."""
        st = self._get(domain)
        st.failure_timestamps.clear()
        if st.circuit_state != "CLOSED":
            logger.info("[RetailerGuard] %s circuit CLOSED after successful probe", normalize_retailer_domain(domain))
        st.circuit_state = "CLOSED"
        st.opened_at = None
        st.open_until = None
        st.last_error_reason = None
        st.last_error_status = None

    def record_failure(
        self,
        domain: str,
        reason: str = "request_failed",
        status_code: Optional[int] = None,
        now: Optional[float] = None,
    ) -> str:
        """
        Record a failure (403, 429, timeout, captcha).
        Trips circuit OPEN for 20 minutes if `failure_threshold` failures occur
        within `failure_window_seconds`.
        """
        canon = normalize_retailer_domain(domain)
        st = self._get(canon)
        t = now if now is not None else time.time()

        st.total_failures += 1
        st.last_error_reason = reason
        st.last_error_status = status_code

        # Prune failures outside the 2-minute rolling window
        cutoff = t - self.failure_window_seconds
        while st.failure_timestamps and st.failure_timestamps[0] < cutoff:
            st.failure_timestamps.popleft()
        st.failure_timestamps.append(t)

        if st.circuit_state == "HALF_OPEN" or len(st.failure_timestamps) >= self.failure_threshold:
            st.circuit_state = "OPEN"
            st.opened_at = t
            st.open_until = t + self.cooldown_seconds
            logger.warning(
                "[RetailerGuard] Circuit OPENED for %s for %ds (failures_in_window=%d, reason=%s, status=%s)",
                canon,
                int(self.cooldown_seconds),
                len(st.failure_timestamps),
                reason,
                status_code,
            )

        return st.circuit_state

    def get_status(self, now: Optional[float] = None) -> Dict[str, Any]:
        """Return per-retailer circuit breaker & rate limiter observability snapshot."""
        t = now if now is not None else time.time()
        snapshot: Dict[str, Any] = {}
        for domain, st in sorted(self._states.items()):
            # Refresh OPEN -> HALF_OPEN view accurately
            state = st.circuit_state
            cooldown_remaining = 0
            if state == "OPEN" and st.open_until is not None:
                rem = st.open_until - t
                if rem <= 0:
                    state = "HALF_OPEN"
                else:
                    cooldown_remaining = int(rem)
            cutoff = t - self.failure_window_seconds
            recent_failures = sum(1 for ts in st.failure_timestamps if ts >= cutoff)
            snapshot[domain] = {
                "state": state,
                "failures_in_window": recent_failures,
                "failure_threshold": self.failure_threshold,
                "cooldown_remaining_seconds": cooldown_remaining,
                "open_until": datetime.fromtimestamp(st.open_until, tz=timezone.utc).isoformat()
                if st.open_until and state == "OPEN"
                else None,
                "last_error_reason": st.last_error_reason,
                "last_error_status": st.last_error_status,
                "total_requests": st.total_requests,
                "total_failures": st.total_failures,
                "total_blocked_by_circuit": st.total_blocked_by_circuit,
            }
        return snapshot


# Global singleton RetailerGuard
retailer_guard = RetailerGuard()
