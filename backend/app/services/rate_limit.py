"""
Sliding-window in-memory rate limiter with per-session, per-IP, and global daily ceiling guards.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Dict, List


class RateLimitManager:
    def __init__(self):
        self._lock = threading.Lock()
        # key -> list of float timestamps
        self._requests: Dict[str, List[float]] = defaultdict(list)
        # day_key (YYYY-MM-DD) -> count
        self._daily_global: Dict[str, int] = defaultdict(int)
        # (day_key, session_id) -> count
        self._daily_session: Dict[str, int] = defaultdict(int)

    def _today_key(self) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime())

    def check_rate_limit(self, key: str, limit: int, window_seconds: float = 60.0) -> bool:
        """Returns True if request is ALLOWED under sliding window, False if limit exceeded."""
        if limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            timestamps = [t for t in self._requests[key] if t > cutoff]
            if len(timestamps) >= limit:
                self._requests[key] = timestamps
                return False
            timestamps.append(now)
            self._requests[key] = timestamps
            return True

    def check_session_daily_limit(self, session_id: str, limit: int) -> bool:
        """Returns True if session hasn't exceeded its daily quota."""
        if limit <= 0 or not session_id:
            return True
        key = f"{self._today_key()}:{session_id}"
        with self._lock:
            count = self._daily_session[key]
            return count < limit

    def check_global_daily_limit(self, limit: int) -> bool:
        """Returns True if the entire system hasn't exceeded the global daily limit."""
        if limit <= 0:
            return True
        key = self._today_key()
        with self._lock:
            count = self._daily_global[key]
            return count < limit

    def record_usage(self, session_id: str) -> None:
        """Increments daily session and global usage counters."""
        today = self._today_key()
        with self._lock:
            self._daily_global[today] += 1
            if session_id:
                self._daily_session[f"{today}:{session_id}"] += 1

    def get_session_daily_count(self, session_id: str) -> int:
        today = self._today_key()
        with self._lock:
            return self._daily_session.get(f"{today}:{session_id}", 0)

    def get_global_daily_count(self) -> int:
        today = self._today_key()
        with self._lock:
            return self._daily_global.get(today, 0)

    def reset_for_tests(self) -> None:
        with self._lock:
            self._requests.clear()
            self._daily_global.clear()
            self._daily_session.clear()


limiter = RateLimitManager()
