"""
Adapter over community deal feeds (DesiDime deals and RSS feeds).

Features:
- Dual-parser: supports both HTML scraping of live community deals (/deals) and RSS/Atom feeds
- In-memory & SQLite caching with configurable TTL (default 15 minutes)
- Request throttling, concurrency limiting, and single-flight debouncing
- Background stale-while-revalidate: returns cached deals if upstream is rate-limited or unavailable
- Clean keyword search with NO_RESULTS instead of false RATE_LIMITED errors
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from bs4 import BeautifulSoup
import feedparser

from ...config import settings
from ...models import Availability, ExtractionMethod, RawOffer, ScrapeResult, StoreStatus
from ...services.image_extractor import validate_image_url
from ..base import BaseStoreAdapter
from .price_utils import parse_discount_pct, parse_price

logger = logging.getLogger("dealfinder.deal_feed")

DEFAULT_FEED_URL = "https://www.desidime.com/deals"


def _entry_to_offer(entry) -> Optional[RawOffer]:
    """Parse a feedparser entry (RSS / Atom)."""
    title = getattr(entry, "title", None)
    link = getattr(entry, "link", None)
    if not title or not link:
        return None

    summary = getattr(entry, "summary", "") or ""
    blob = f"{title} {summary}"

    price = parse_price(title) or parse_price(summary)
    if not price or price <= 0:
        return None
    discount = parse_discount_pct(blob)

    image_url = None
    if getattr(entry, "media_content", None):
        try:
            image_url = entry.media_content[0].get("url")
        except (IndexError, AttributeError, KeyError):
            image_url = None

    mrp = None
    if price and discount:
        try:
            mrp = round(price / (1 - discount / 100), 2) if discount < 100 else None
        except ZeroDivisionError:
            mrp = None

    return RawOffer(
        store_id="desidime_feed",
        store_name="DesiDime (community deal)",
        source_title=title,
        url=link,
        raw_price=price,
        mrp=mrp,
        currency="INR",
        availability=Availability.UNKNOWN,
        image_url=image_url,
        extraction_method=ExtractionMethod.FALLBACK_TEXT,
        price_basis="currency_marked",
    )


def _html_to_offers(html: str, max_results: int = 40) -> List[RawOffer]:
    """Parse community deals from DesiDime HTML page."""
    soup = BeautifulSoup(html, "lxml")
    offers: List[RawOffer] = []
    seen_urls = set()

    deal_links = soup.find_all(
        "a",
        href=lambda h: h and h.startswith("/deals/") and not h.startswith("/deals/new"),
    )

    for a in deal_links:
        if len(offers) >= max_results:
            break
        raw_href = a.get("href", "").split("?")[0]
        if not raw_href or raw_href in seen_urls:
            continue
        seen_urls.add(raw_href)

        raw_title = a.get_text(" ", strip=True)
        if not raw_title or len(raw_title) < 5:
            continue

        # Strip degree symbols or score prefixes like "894°"
        if "°" in raw_title[:10]:
            raw_title = raw_title.split("°", 1)[1].strip()

        full_url = f"https://www.desidime.com{raw_href}"

        # Find price strictly from a currency-marked element within the deal card
        card = a.find_parent("article") or a.find_parent("div", class_=lambda c: c and "deal" in str(c)) or a.find_parent("div")
        price = None
        if card:
            price_el = card.find(text=re.compile(r"(?:₹|rs\.?|inr)\s*[\d,]+", re.I))
            if price_el:
                price = parse_price(str(price_el))
            else:
                for el in card.find_all(class_=lambda c: c and "price" in str(c).lower()):
                    p_txt = el.get_text(" ", strip=True)
                    if any(cur in p_txt.lower() for cur in ("₹", "rs", "inr")):
                        price = parse_price(p_txt)
                        if price:
                            break

        if not price or price <= 0:
            continue

        # Image thumbnail
        image_url = None
        if card:
            img = card.find("img")
            if img:
                raw_img = img.get("data-src") or img.get("src")
                if raw_img and validate_image_url(raw_img, store_id="desidime_feed"):
                    image_url = raw_img

        offers.append(
            RawOffer(
                store_id="desidime_feed",
                store_name="DesiDime (community deal)",
                source_title=raw_title,
                url=full_url,
                raw_price=price,
                currency="INR",
                availability=Availability.UNKNOWN,
                image_url=image_url,
                extraction_method=ExtractionMethod.FALLBACK_TEXT,
                price_basis="currency_marked",
            )
        )

    return offers


class DealFeedAdapter(BaseStoreAdapter):
    store_id = "desidime_feed"
    store_name = "DesiDime (community deal)"

    # In-memory shared state across instances
    _cached_offers: List[RawOffer] = []
    _cached_at: Optional[datetime] = None
    _last_fetch_ts: float = 0.0
    _lock = asyncio.Lock()

    def __init__(self, feed_url: Optional[str] = None):
        self.feed_url = feed_url or settings.desidime_feed_url or DEFAULT_FEED_URL

    async def _fetch_fresh_offers(self) -> tuple[Optional[List[RawOffer]], Optional[int]]:
        """Fetch and parse live deals from feed URL."""
        from . import base_scraper

        headers = base_scraper.random_headers(referer="https://www.desidime.com/")
        body, status = await base_scraper.fetch_html(
            self.feed_url,
            cache_prefix="deal_feed",
            referer="https://www.desidime.com/",
            use_cache=False,  # managed via in-memory TTL & stale-while-revalidate below
        )

        if not body or status != 200:
            return None, status

        # XML / RSS / Atom feed
        if body.lstrip().startswith(("<?xml", "<rss", "<feed")):
            feed = feedparser.parse(body)
            offers = []
            for entry in feed.entries:
                o = _entry_to_offer(entry)
                if o:
                    offers.append(o)
            return offers, 200

        # HTML page
        offers = await asyncio.to_thread(_html_to_offers, body)
        return offers, 200

    async def fetch_all(self, max_results: int = 40) -> ScrapeResult:
        """Fetch deals with throttling, in-memory TTL caching, and stale-while-revalidate."""
        ttl = timedelta(minutes=settings.desidime_cache_ttl_minutes)
        now = datetime.now(timezone.utc)

        # 1. Check in-memory cache
        if DealFeedAdapter._cached_offers and DealFeedAdapter._cached_at:
            if now - DealFeedAdapter._cached_at < ttl:
                return ScrapeResult(
                    store_id=self.store_id,
                    status=StoreStatus.SUCCESS,
                    offers=DealFeedAdapter._cached_offers[:max_results],
                )

        # 2. Concurrency limiting & single-flight debouncing
        async with DealFeedAdapter._lock:
            # Re-check cache after acquiring lock
            if DealFeedAdapter._cached_offers and DealFeedAdapter._cached_at:
                if now - DealFeedAdapter._cached_at < ttl:
                    return ScrapeResult(
                        store_id=self.store_id,
                        status=StoreStatus.SUCCESS,
                        offers=DealFeedAdapter._cached_offers[:max_results],
                    )

            # Minimum interval throttling between outbound requests
            time_since_last = time.time() - DealFeedAdapter._last_fetch_ts
            min_interval = settings.desidime_min_interval_seconds
            if time_since_last < min_interval:
                await asyncio.sleep(min_interval - time_since_last)

            DealFeedAdapter._last_fetch_ts = time.time()
            fresh_offers, status = await self._fetch_fresh_offers()

            if fresh_offers and len(fresh_offers) > 0:
                DealFeedAdapter._cached_offers = fresh_offers
                DealFeedAdapter._cached_at = datetime.now(timezone.utc)
                return ScrapeResult(
                    store_id=self.store_id,
                    status=StoreStatus.SUCCESS,
                    offers=fresh_offers[:max_results],
                )

            # 3. Stale-while-revalidate fallback
            if DealFeedAdapter._cached_offers:
                logger.info("Serving %d stale DesiDime deals from cache after status %s", len(DealFeedAdapter._cached_offers), status)
                return ScrapeResult(
                    store_id=self.store_id,
                    status=StoreStatus.SUCCESS,
                    offers=DealFeedAdapter._cached_offers[:max_results],
                )

            # 4. Total failure (no cache available)
            error_desc = f"http {status}" if status else "network error"
            return ScrapeResult(
                store_id=self.store_id,
                status=StoreStatus.RATE_LIMITED if status == 429 else StoreStatus.BLOCKED,
                error_message=f"feed unavailable ({error_desc})",
            )

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        """Search feed deals by keywords. Returns NO_RESULTS gracefully if no keywords match."""
        res = await self.fetch_all(max_results=60)
        if res.status != StoreStatus.SUCCESS:
            return res

        keywords = [k.lower() for k in query.split() if len(k) > 1]
        matched = [
            o for o in res.offers
            if not keywords or any(k in o.source_title.lower() for k in keywords)
        ][:max_results]

        if not matched:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.NO_RESULTS)

        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=matched)
