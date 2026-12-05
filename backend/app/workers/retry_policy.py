"""
Exponential Backoff, Retry-After Parsing (Seconds & HTTP-Date), and Retry Policy.
"""
from __future__ import annotations

import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504, 408}
NON_RETRYABLE_RESTRICTION_CODES = {403, 401}


def parse_retry_after(header_value: Optional[str], now: Optional[datetime] = None) -> Optional[float]:
    """
    Parse HTTP `Retry-After` header in either:
    - delta-seconds (e.g. "120")
    - HTTP-date (e.g. "Wed, 21 Oct 2026 07:28:00 GMT")
    Returns wait duration in seconds (>= 0.0) or None if missing/invalid.
    """
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None

    # 1. Integer / float seconds
    try:
        secs = float(raw)
        return max(0.0, secs)
    except ValueError:
        pass

    # 2. HTTP-date
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ref = now or datetime.now(timezone.utc)
        return max(0.0, (dt - ref).total_seconds())
    except Exception:
        return None


def compute_backoff_seconds(
    attempt: int,
    *,
    base_seconds: float = 2.0,
    max_seconds: float = 120.0,
    jitter_ratio: float = 0.25,
    retry_after_header: Optional[str] = None,
    now: Optional[datetime] = None,
) -> float:
    """Compute bounded exponential backoff with jitter, honoring Retry-After if larger."""
    exp = min(max_seconds, base_seconds * (2 ** max(0, attempt - 1)))
    jitter = exp * random.uniform(0.0, jitter_ratio)
    wait_s = min(max_seconds, exp + jitter)

    ra = parse_retry_after(retry_after_header, now=now)
    if ra is not None:
        wait_s = min(max_seconds * 5, max(wait_s, ra))
    return round(wait_s, 3)


def should_retry_http_outcome(
    status_code: Optional[int],
    *,
    is_captcha: bool = False,
    timed_out: bool = False,
    attempt: int = 1,
    max_attempts: int = 3,
) -> bool:
    """
    Retry only on 429, 5xx, and timeouts within max_attempts.
    Never retry immediately on 403 or CAPTCHA pages — record restriction event instead.
    """
    if attempt >= max_attempts:
        return False
    if is_captcha or status_code in NON_RETRYABLE_RESTRICTION_CODES:
        return False
    if timed_out:
        return True
    if status_code is not None and status_code in RETRYABLE_STATUS_CODES:
        return True
    return False
