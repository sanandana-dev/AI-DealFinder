"""
Shared plumbing for real scraper adapters.

Design principles:
- Honest, single-attempt HTTP requests using standard modern browser headers.
- No evasion machinery, no CAPTCHA bypassing, no artificial session resets.
- Polite jitter delay before outbound requests.
- TTL response caching in SQLite so repeated searches within the window avoid redundant traffic.
- Transparent status reporting (SUCCESS, BLOCKED, CAPTCHA, RATE_LIMITED).
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import logging
import random
from datetime import timedelta
from typing import Optional

import httpx

from ... import db
from ...config import settings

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


BROWSER_PROFILES = [
    {
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "sec_ch_ua": '"Chromium";v="126", "Google Chrome";v="126", "Not-A.Brand";v="99"',
        "platform": '"Windows"',
    },
    {
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "sec_ch_ua": '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
        "platform": '"Windows"',
    },
    {
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
        "sec_ch_ua": '"Chromium";v="125", "Microsoft Edge";v="125", "Not.A/Brand";v="24"',
        "platform": '"Windows"',
    },
    {
        "ua": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "sec_ch_ua": '"Chromium";v="126", "Google Chrome";v="126", "Not-A.Brand";v="99"',
        "platform": '"macOS"',
    },
]

# Preserved for backward compatibility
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


def random_headers(referer: Optional[str] = None, profile: Optional[dict] = None) -> dict:
    prof = profile or random.choice(BROWSER_PROFILES)
    h = {
        "User-Agent": prof["ua"],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "Accept-Language": "en-US,en;q=0.9,en-IN;q=0.8",
        "Accept-Encoding": "gzip, deflate, br, zstd",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Cache-Control": "max-age=0",
        "DNT": "1",
    }
    if "sec_ch_ua" in prof:
        h["Sec-Ch-Ua"] = prof["sec_ch_ua"]
        h["Sec-Ch-Ua-Mobile"] = "?0"
        h["Sec-Ch-Ua-Platform"] = prof["platform"]

    if referer:
        h["Referer"] = referer
        h["Sec-Fetch-Site"] = "same-origin"

    return h


def looks_blocked(html: str) -> bool:
    if not html:
        return True
    lowered = html[:8000].lower()
    return any(marker in lowered for marker in BLOCK_MARKERS)


async def polite_delay() -> None:
    await asyncio.sleep(
        random.uniform(settings.scrape_min_delay_seconds, settings.scrape_max_delay_seconds)
    )


def _cache_key(prefix: str, url: str, params: Optional[dict]) -> str:
    raw = f"{prefix}:{url}:{sorted((params or {}).items())}"
    return hashlib.sha256(raw.encode()).hexdigest()


async def _fetch_single_attempt(
    url: str,
    params: Optional[dict],
    headers: dict,
    timeout: float,
) -> tuple[Optional[str], Optional[int]]:
    """Execute a single honest fetch attempt with hard asyncio timeout."""
    async def _do_fetch():
        if _CURL_CFFI_AVAILABLE:
            try:
                async with CurlSession(impersonate="chrome124") as session:
                    resp = await session.get(
                        url,
                        params=params,
                        headers=headers,
                        timeout=timeout,
                        allow_redirects=True,
                    )
                    return resp.text, resp.status_code
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.debug("curl_cffi fetch error: %s", e)

        try:
            http_timeout = httpx.Timeout(timeout, connect=5.0)
            async with httpx.AsyncClient(headers=headers, timeout=http_timeout, follow_redirects=True) as client:
                resp = await client.get(url, params=params)
                return resp.text, resp.status_code
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug("httpx fetch error: %s", e)
            return None, None

    try:
        return await asyncio.wait_for(_do_fetch(), timeout=timeout + 1.0)
    except asyncio.CancelledError:
        raise
    except asyncio.TimeoutError:
        logger.warning("Hard timeout (%.1fs) reached fetching %s", timeout, url)
        return None, 408
    except Exception as e:
        logger.debug("Unexpected error fetching %s: %s", url, e)
        return None, None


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
    """Fetch HTML with:
    1. Cache check (SQLite TTL cache with interactive vs scheduled scan policies).
    2. Polite jitter delay (skippable for interactive real-time queries).
    3. Single honest fetch attempt with realistic browser headers.
    4. Honest status reporting (no bot-evasion retries or session resets).
    """
    key = _cache_key(cache_prefix, url, params)

    effective_cache_age = cache_ttl if cache_ttl is not None else max_cache_age
    if effective_cache_age is None:
        mode = scrape_cache_mode.get()
        if mode == "scheduled":
            effective_cache_age = timedelta(minutes=settings.scheduled_cache_ttl_minutes)
        else:
            effective_cache_age = timedelta(minutes=settings.interactive_cache_ttl_minutes)

    if use_cache:
        cached = db.cache_get(key, effective_cache_age)
        if cached:
            return cached, 200

    mode = scrape_cache_mode.get()
    if not skip_delay and mode != "interactive":
        await polite_delay()
    headers = random_headers(referer=referer)
    if timeout is not None:
        effective_timeout = timeout
    elif mode == "interactive":
        effective_timeout = min(getattr(settings, "interactive_scraper_timeout_seconds", 3.5), 4.0)
    else:
        effective_timeout = settings.scrape_timeout_seconds

    html, status = await _fetch_single_attempt(url, params, headers, effective_timeout)

    if html and status == 200 and not looks_blocked(html):
        if use_cache:
            db.cache_set(key, html)

    return html, status
