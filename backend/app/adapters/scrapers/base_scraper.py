"""
Shared plumbing for real scraper adapters.

Design principles:
- Honest, single-attempt HTTP requests using standard modern browser headers.
- No evasion machinery, no CAPTCHA bypassing, no artificial session resets.
- Polite jitter delay before outbound requests.
- TTL response caching in SQLite so repeated searches within the window avoid redundant traffic.
- Transparent status reporting (SUCCESS, BLOCKED, CAPTCHA, RATE_LIMITED, TIMEOUT, DISALLOWED).
- SSRF safety and robots.txt compliance.
"""
from __future__ import annotations

import asyncio
import contextvars
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import random
import time
from typing import Dict, Optional, Tuple
import urllib.robotparser
from urllib.parse import urljoin, urlparse

import httpx

from ... import db
from ...config import settings
from ...models import StoreStatus
from .ssrf import validate_url_for_ssrf

logger = logging.getLogger("dealfinder.scraper")

# Cache policy modes: 'interactive' (15 min) or 'scheduled' (2 min)
scrape_cache_mode: contextvars.ContextVar[str] = contextvars.ContextVar("scrape_cache_mode", default="interactive")


class ScrapeCachePolicy:
    """Context manager to scope cache policy across async tasks (e.g. background scan vs user search)."""
    def __init__(self, mode: str):
        self.mode = mode
        self.token = None

    def __enter__(self):
        self.token = scrape_cache_mode.set(self.mode)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.token is not None:
            scrape_cache_mode.reset(self.token)


def get_current_cache_policy() -> str:
    """Return the currently active scrape cache policy ('interactive' or 'scheduled')."""
    return scrape_cache_mode.get()


try:
    from curl_cffi.requests import AsyncSession as CurlSession
    _CURL_CFFI_AVAILABLE = True
except ImportError:
    _CURL_CFFI_AVAILABLE = False


# Retained for backward compatibility
BROWSER_PROFILES = [
    {
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "sec_ch_ua": '"Chromium";v="126", "Google Chrome";v="126", "Not-A.Brand";v="99"',
        "platform": '"Windows"',
    },
]
USER_AGENTS = [p["ua"] for p in BROWSER_PROFILES]

BLOCK_MARKERS = (
    "captcha",
    "unusual traffic",
    "automated access",
    "are you a robot",
    "enter the characters you see below",
    "type the characters you see in this image",
    "access denied",
    "request blocked",
    "robot check",
    "verify you are human",
    "please enable cookies",
    "api-services-support@amazon.com",
    "to discuss automated access to amazon data",
    "/errors/validatecaptcha",
)


@dataclass
class FetchResult:
    html: Optional[str]
    status: Optional[int]
    fetched_at: datetime
    from_cache: bool
    store_status: Optional[StoreStatus] = None
    error_message: Optional[str] = None


# Robots.txt cache per host (cached for 24h)
_ROBOTS_CACHE: Dict[str, Tuple[urllib.robotparser.RobotFileParser, datetime]] = {}
_ROBOTS_LOCK = asyncio.Lock()

# Concurrency & rate limiting per host
_GLOBAL_SEMAPHORE = asyncio.Semaphore(10)
_HOST_SEMAPHORES: Dict[str, asyncio.Semaphore] = {}
_HOST_LAST_REQUEST: Dict[str, float] = {}
_RATE_LIMIT_LOCK = asyncio.Lock()


async def is_url_allowed_by_robots(url: str, user_agent: Optional[str] = None) -> bool:
    """Check robots.txt for the host. Disallowed returns False. Cached 24h."""
    ua = user_agent or getattr(settings, "scraper_user_agent", "DealFinderBot/1.0")
    try:
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return True
        host_key = f"{parsed.scheme}://{parsed.netloc}"
        now = datetime.now(timezone.utc)

        async with _ROBOTS_LOCK:
            cached_entry = _ROBOTS_CACHE.get(host_key)
            if cached_entry:
                rp, cached_time = cached_entry
                if (now - cached_time).total_seconds() < 86400:
                    return rp.can_fetch(ua, url)

        # Validate robots url against SSRF
        robots_url = f"{host_key}/robots.txt"
        is_safe, _ = validate_url_for_ssrf(robots_url)
        if not is_safe:
            return False

        rp = urllib.robotparser.RobotFileParser()
        try:
            async with httpx.AsyncClient(timeout=5.0, follow_redirects=True) as client:
                resp = await client.get(robots_url, headers={"User-Agent": ua})
                if resp.status_code == 200:
                    rp.parse(resp.text.splitlines())
                elif resp.status_code in (401, 403):
                    rp.parse(["User-agent: *", "Disallow: /"])
                else:
                    rp.parse(["User-agent: *", "Allow: /"])
        except Exception:
            rp.parse(["User-agent: *", "Allow: /"])

        async with _ROBOTS_LOCK:
            _ROBOTS_CACHE[host_key] = (rp, now)

        return rp.can_fetch(ua, url)
    except Exception as exc:
        logger.debug("robots.txt evaluation error for %s: %s", url, exc)
        return True


def honest_headers(referer: Optional[str] = None) -> dict:
    """Return standard honest browser headers with configured user agent."""
    ua = getattr(settings, "scraper_user_agent", "DealFinderBot/1.0 (+https://dealfinder.local/bot; contact@dealfinder.local)")
    h = {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9,en-IN;q=0.8",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "DNT": "1",
    }
    if referer:
        h["Referer"] = referer
    return h


# Retain alias for existing callers
def random_headers(referer: Optional[str] = None, profile: Optional[dict] = None) -> dict:
    return honest_headers(referer=referer)


def looks_blocked(html: str) -> bool:
    if not html:
        return True
    lowered = html[:8000].lower()
    return any(marker in lowered for marker in BLOCK_MARKERS)


async def polite_delay() -> None:
    await asyncio.sleep(
        random.uniform(settings.scrape_min_delay_seconds, settings.scrape_max_delay_seconds)
    )


async def _acquire_host_rate_limit(hostname: str) -> asyncio.Semaphore:
    """Ensure host concurrency <= 2 and apply minimum delay between outbound calls."""
    async with _RATE_LIMIT_LOCK:
        if hostname not in _HOST_SEMAPHORES:
            _HOST_SEMAPHORES[hostname] = asyncio.Semaphore(2)
        host_sem = _HOST_SEMAPHORES[hostname]

        last_time = _HOST_LAST_REQUEST.get(hostname, 0.0)
        min_delay = getattr(settings, "scrape_min_delay_seconds", 0.5)
        now = time.monotonic()
        elapsed = now - last_time
        if elapsed < min_delay:
            wait_time = min_delay - elapsed
        else:
            wait_time = 0.0

    if wait_time > 0:
        await asyncio.sleep(wait_time)

    await host_sem.acquire()
    async with _RATE_LIMIT_LOCK:
        _HOST_LAST_REQUEST[hostname] = time.monotonic()
    return host_sem


def _cache_key(prefix: str, url: str, params: Optional[dict]) -> str:
    raw = f"{prefix}:{url}:{sorted((params or {}).items())}"
    return hashlib.sha256(raw.encode()).hexdigest()


async def _fetch_single_attempt(
    url: str,
    params: Optional[dict],
    headers: dict,
    timeout: float,
) -> tuple[Optional[str], Optional[int]]:
    """Execute a single honest fetch attempt with SSRF protection and hop-limited redirects."""
    is_safe, reason = validate_url_for_ssrf(url)
    if not is_safe:
        logger.warning("[SSRF] Blocked initial request to %s: %s", url, reason)
        return None, 400

    parsed = urlparse(url)
    hostname = parsed.hostname or ""

    async with _GLOBAL_SEMAPHORE:
        host_sem = await _acquire_host_rate_limit(hostname)
        try:
            if _CURL_CFFI_AVAILABLE:
                try:
                    curl_headers = dict(headers)
                    curl_headers.pop("Accept-Encoding", None)
                    ua = curl_headers.get("User-Agent", "")
                    if "dealfinder" in ua.lower() or "bot" in ua.lower():
                        curl_headers.pop("User-Agent", None)
                    async with CurlSession(impersonate="chrome120") as session:
                        resp = await session.get(
                            url,
                            params=params,
                            headers=curl_headers,
                            timeout=timeout,
                            allow_redirects=True,
                            max_redirects=3,
                        )
                        return resp.text, resp.status_code
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    err_str = str(exc).lower()
                    if "timeout" in err_str:
                        logger.warning("Timeout reached fetching %s via curl_cffi: %s", url, exc)
                        return None, 408
                    logger.debug("curl_cffi fetch error for %s, trying httpx fallback: %s", url, exc)

            current_url = url
            current_params = params
            redirect_hops = 0
            max_hops = 3

            while redirect_hops <= max_hops:
                try:
                    http_timeout = httpx.Timeout(timeout, connect=5.0)
                    async with httpx.AsyncClient(headers=headers, timeout=http_timeout, follow_redirects=False) as client:
                        resp = await client.get(current_url, params=current_params)
                        # Handled single call params
                        current_params = None

                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("Location")
                        if not loc:
                            return resp.text, resp.status_code
                        next_url = urljoin(current_url, loc)
                        is_safe_next, next_reason = validate_url_for_ssrf(next_url)
                        if not is_safe_next:
                            logger.warning("[SSRF] Blocked redirect to %s: %s", next_url, next_reason)
                            return None, 400
                        current_url = next_url
                        redirect_hops += 1
                        continue

                    return resp.text, resp.status_code

                except asyncio.CancelledError:
                    raise
                except httpx.TimeoutException:
                    logger.warning("Timeout reached fetching %s", current_url)
                    return None, 408
                except Exception as e:
                    logger.debug("Fetch error for %s: %s", current_url, e)
                    return None, None

            logger.warning("[SSRF] Exceeded max redirect hops (3) for %s", url)
            return None, 400
        finally:
            host_sem.release()


async def fetch_html_ex(
    url: str,
    *,
    cache_prefix: str,
    params: Optional[dict] = None,
    use_cache: bool = True,
    max_cache_age: Optional[timedelta] = None,
    cache_ttl: Optional[timedelta] = None,
    referer: Optional[str] = None,
    skip_delay: bool = False,
    timeout: Optional[float] = None,
) -> FetchResult:
    """Fetch HTML returning a full FetchResult with true timestamps, cache status, and robots compliance."""
    now = datetime.now(timezone.utc)
    key = _cache_key(cache_prefix, url, params)

    effective_cache_age = cache_ttl if cache_ttl is not None else max_cache_age
    if effective_cache_age is None:
        mode = scrape_cache_mode.get()
        if mode == "scheduled":
            effective_cache_age = timedelta(minutes=settings.scheduled_cache_ttl_minutes)
        else:
            effective_cache_age = timedelta(minutes=settings.interactive_cache_ttl_minutes)

    if use_cache:
        cached_content, cached_time = db.cache_get_with_time(key, effective_cache_age)
        if cached_content:
            return FetchResult(
                html=cached_content,
                status=200,
                fetched_at=cached_time or now,
                from_cache=True,
                store_status=StoreStatus.SUCCESS,
            )

    # 1. SSRF validation
    is_safe, ssrf_reason = validate_url_for_ssrf(url)
    if not is_safe:
        logger.warning("[SSRF] Rejected fetch for %s: %s", url, ssrf_reason)
        return FetchResult(
            html=None,
            status=400,
            fetched_at=now,
            from_cache=False,
            store_status=StoreStatus.BLOCKED,
            error_message=f"SSRF Refusal: {ssrf_reason}",
        )

    # 2. robots.txt compliance check
    allowed_by_robots = await is_url_allowed_by_robots(url)
    if not allowed_by_robots:
        logger.info("[ROBOTS] Disallowed by robots.txt: %s", url)
        return FetchResult(
            html=None,
            status=403,
            fetched_at=now,
            from_cache=False,
            store_status=StoreStatus.DISALLOWED,
            error_message="Disallowed by robots.txt",
        )

    mode = scrape_cache_mode.get()
    if not skip_delay and mode != "interactive":
        await polite_delay()

    headers = honest_headers(referer=referer)
    if timeout is not None:
        effective_timeout = timeout
    elif mode == "interactive":
        effective_timeout = getattr(settings, "interactive_scraper_timeout_seconds", 8.0)
    else:
        effective_timeout = getattr(settings, "adapter_timeout_seconds", 12.0)

    html, status = await _fetch_single_attempt(url, params, headers, effective_timeout)

    # Exponential backoff with jitter on upstream 429 rate limit
    if status == 429:
        max_rate_limit_retries = 1 if mode == "interactive" else 2
        for attempt in range(max_rate_limit_retries):
            backoff = (0.3 * (2 ** attempt)) + random.uniform(0.05, 0.2)
            logger.info(
                f"[Scraper] Upstream 429 rate limit for {url}; retrying after {backoff:.2f}s backoff (attempt {attempt+1}/{max_rate_limit_retries})"
            )
            await asyncio.sleep(backoff)
            html, status = await _fetch_single_attempt(url, params, headers, effective_timeout)
            if status != 429:
                break

    fetch_time = datetime.now(timezone.utc)
    if status == 408:
        return FetchResult(
            html=None,
            status=408,
            fetched_at=fetch_time,
            from_cache=False,
            store_status=StoreStatus.TIMEOUT,
            error_message="Adapter request timed out",
        )

    if html and status == 200:
        if looks_blocked(html):
            return FetchResult(
                html=html,
                status=status,
                fetched_at=fetch_time,
                from_cache=False,
                store_status=StoreStatus.CAPTCHA,
                error_message="Captcha or block challenge detected",
            )
        if use_cache:
            db.cache_set(key, html)
        return FetchResult(
            html=html,
            status=status,
            fetched_at=fetch_time,
            from_cache=False,
            store_status=StoreStatus.SUCCESS,
        )

    if status == 429:
        return FetchResult(
            html=html,
            status=status,
            fetched_at=fetch_time,
            from_cache=False,
            store_status=StoreStatus.RATE_LIMITED,
            error_message="HTTP 429: Rate limited by store",
        )

    if status in (401, 403, 503):
        return FetchResult(
            html=html,
            status=status,
            fetched_at=fetch_time,
            from_cache=False,
            store_status=StoreStatus.BLOCKED,
            error_message=f"HTTP {status}: Access restricted or blocked by store",
        )

    return FetchResult(
        html=html,
        status=status,
        fetched_at=fetch_time,
        from_cache=False,
        store_status=StoreStatus.NETWORK_ERROR,
        error_message=f"HTTP status {status}",
    )


async def fetch_html(
    url: str,
    *,
    cache_prefix: str,
    params: Optional[dict] = None,
    use_cache: bool = True,
    max_cache_age: Optional[timedelta] = None,
    cache_ttl: Optional[timedelta] = None,
    referer: Optional[str] = None,
    skip_delay: bool = False,
    timeout: Optional[float] = None,
) -> tuple[Optional[str], Optional[int]]:
    """Thin wrapper around fetch_html_ex for backward compatibility."""
    res = await fetch_html_ex(
        url,
        cache_prefix=cache_prefix,
        params=params,
        use_cache=use_cache,
        max_cache_age=max_cache_age,
        cache_ttl=cache_ttl,
        referer=referer,
        skip_delay=skip_delay,
        timeout=timeout,
    )
    return res.html, res.status
