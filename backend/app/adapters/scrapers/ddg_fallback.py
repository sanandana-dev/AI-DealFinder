"""
Last-resort adapter: when Amazon/Flipkart scraping and the deal feed all
come back empty for a query, fall back to a free DuckDuckGo text search to
at least locate *something* plausible, rather than telling the user "no
results" when a general web search would have found the product.

Search strategy: targets `"{query}" site:amazon.in OR site:flipkart.com`
so results are real product pages, not random review blogs.

This is deliberately treated as lower-confidence than the direct-catalog
adapters everywhere downstream: extraction_method is FALLBACK_TEXT and the
price is regex-guessed out of a search snippet, which is much less
reliable than parsing an actual product page. The orchestrator's existing
confidence math already penalizes FALLBACK_TEXT appropriately — nothing
special is needed here beyond being honest about the source.

`duckduckgo_search` is a synchronous library; calls are pushed into a
thread via asyncio.to_thread so they don't block the event loop.
"""
from __future__ import annotations

import asyncio
from typing import List, Optional
from urllib.parse import urlparse

from ...models import Availability, ExtractionMethod, RawOffer, ScrapeResult, StoreStatus
from ..base import BaseStoreAdapter
from .price_utils import parse_price

import logging

logger = logging.getLogger("dealfinder.ddg_fallback")

try:
    from duckduckgo_search import DDGS
    # Normalize primp impersonates for compatibility with primp >= 2.0
    if hasattr(DDGS, "_impersonates"):
        DDGS._impersonates = ("chrome", "safari", "firefox", "edge")
except (ImportError, ModuleNotFoundError):
    try:
        from ddgs import DDGS  # type: ignore
        if hasattr(DDGS, "_impersonates"):
            DDGS._impersonates = ("chrome", "safari", "firefox", "edge")
    except (ImportError, ModuleNotFoundError):
        DDGS = None  # type: ignore

# Domains we trust to return real product pages
_TRUSTED_DOMAINS = ("amazon.in", "flipkart.com", "croma.com", "reliancedigital.in", "tatacliq.com")

# Domains / patterns that should never appear in results
_BLOCKED_PATTERNS = (".example", "localhost", "127.0.0.1", "0.0.0.0")


def _is_valid_result_url(url: Optional[str]) -> bool:
    if not url:
        return False
    if not url.startswith("https://"):
        return False
    if any(bad in url for bad in _BLOCKED_PATTERNS):
        return False
    parsed = urlparse(url)
    # Must have a real TLD (at least one dot in the hostname)
    if "." not in parsed.netloc:
        return False
    return True


def _run_ddg_search(query: str, max_results: int) -> List[dict]:
    if DDGS is None:
        logger.warning("[DDG] DuckDuckGo search library is not installed.")
        return []

    results = []
    # Targeted query: prefer known shopping sites to avoid noise (no exact quotes)
    clean_q_words = " ".join(query.split()[:8])
    targeted = f"{clean_q_words} (site:amazon.in OR site:flipkart.com)"
    try:
        if hasattr(DDGS, "_impersonates"):
            DDGS._impersonates = ("chrome", "safari", "firefox", "edge")
        with DDGS() as ddgs:
            results = list(ddgs.text(targeted, max_results=max_results, region="in-en"))
    except Exception as exc:
        logger.warning("[DDG] Targeted search failed for query '%s': %s", query, exc)

    # If targeted search returns nothing, broaden to general India shopping query
    if not results:
        try:
            if hasattr(DDGS, "_impersonates"):
                DDGS._impersonates = ("chrome", "safari", "firefox", "edge")
            with DDGS() as ddgs:
                results = list(ddgs.text(f"{clean_q_words} buy online India", max_results=max_results, region="in-en"))
        except Exception as exc:
            logger.warning("[DDG] General search failed for query '%s': %s", query, exc)
    return results


def _result_to_offer(result: dict) -> Optional[RawOffer]:
    title = result.get("title")
    url = result.get("href") or result.get("link")
    body = result.get("body") or ""

    if not title or not url:
        return None
    if not _is_valid_result_url(url):
        return None

    price = parse_price(body) or parse_price(title)
    if not price or price <= 0:
        return None

    # Best-effort store attribution from the domain
    store_name = "Web search result"
    store_id_suffix = "web_search"
    for domain, label in (
        ("amazon.in", "Amazon.in"),
        ("flipkart.com", "Flipkart"),
        ("croma.com", "Croma"),
        ("reliancedigital.in", "Reliance Digital"),
        ("tatacliq.com", "Tata CLiQ"),
    ):
        if domain in url:
            store_name = label
            store_id_suffix = domain.split(".")[0]
            break

    return RawOffer(
        store_id="web_search",
        store_name=store_name,
        source_title=title,
        url=url,
        raw_price=price,
        currency="INR",
        availability=Availability.UNKNOWN,
        extraction_method=ExtractionMethod.FALLBACK_TEXT,
        price_basis="currency_marked",
    )


class DuckDuckGoFallbackAdapter(BaseStoreAdapter):
    store_id = "web_search"
    store_name = "Web search (DuckDuckGo)"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        try:
            raw_results = await asyncio.to_thread(_run_ddg_search, query, max_results)
        except Exception as e:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.RATE_LIMITED, error_message=str(e))

        offers = []
        for r in raw_results:
            offer = _result_to_offer(r)
            if offer:
                offers.append(offer)

        if not offers:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.NO_RESULTS)
        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=offers)
