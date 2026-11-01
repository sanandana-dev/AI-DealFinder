"""
Real scraper adapter for flipkart.com search results.

Flipkart ships hashed/obfuscated CSS class names (e.g. `_4rR01T`) that
change on nearly every frontend deploy, which makes selector-based scraping
unusually fragile there. Instead of hardcoding classnames, this adapter
uses a more durable heuristic: product detail links always contain `/p/`
in their href, so we anchor on those and then look for a price pattern in
the same card's text. This is still not immune to structural changes, but
it survives cosmetic class-name churn, which is the most common kind.

URL policy: only `/p/` product-detail links are kept. Search redirect
URLs (`/search?q=`) are explicitly excluded.
"""
from __future__ import annotations

import re
from typing import List, Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from ...models import Availability, ExtractionMethod, RawOffer, ScrapeResult, StoreStatus
from ...services.image_extractor import validate_image_url
from ..base import BaseStoreAdapter
from . import base_scraper
from .price_utils import parse_price

BASE_URL = "https://www.flipkart.com"
SEARCH_URL = BASE_URL + "/search"

_PRICE_PATTERN = re.compile(r"₹\s?[\d,]+")


def _is_product_url(href: str) -> bool:
    """Accept only Flipkart product-detail links (contain /p/), not search pages."""
    if not href:
        return False
    path = urlparse(href).path
    return "/p/" in path


def _find_card_root(anchor):
    """Walk up from a product anchor to a reasonably-sized container likely
    to hold the price/title/image for that single product, without walking
    so far up that we grab the whole results grid.

    Also checks the anchor itself — in some Flipkart layouts, the entire
    product card is wrapped inside the <a> tag (prices are children of the anchor).
    """
    # First check if the anchor itself contains price info (all-in-one anchor pattern)
    anchor_text_len = len(anchor.get_text(strip=True))
    if 20 <= anchor_text_len <= 1200:
        return anchor

    node = anchor
    for _ in range(8):
        if node.parent is None:
            break
        node = node.parent
        text_len = len(node.get_text(strip=True))
        if 20 <= text_len <= 1200:
            return node
    return anchor.parent or anchor


def _extract_title(anchor, card) -> Optional[str]:
    """Try multiple strategies to get a product title from a Flipkart card."""
    # 1. Dedicated title element inside card if present
    for sel in ("div.KzDlHZ", "div._4rR01T", "div.tUxRFH", "a.wjcEIp", "div[class*='title']"):
        el = card.select_one(sel)
        if el:
            txt = el.get_text(strip=True)
            if txt and len(txt) > 5 and "compare" not in txt.lower():
                return txt

    # 2. img alt in card (Flipkart consistently provides the clean product title in img alt)
    for img in card.select("img"):
        t = img.get("alt") or ""
        t_clean = t.strip()
        if len(t_clean) > 5 and not any(k in t_clean.lower() for k in ("logo", "flipkart", "assured", "badge")):
            return t_clean

    # 3. anchor title attr
    t = anchor.get("title")
    if t and len(t) > 5 and "compare" not in t.lower():
        return t.strip()

    # 4. Clean anchor text
    raw_text = anchor.get_text(" ", strip=True)
    cleaned = re.sub(r"^(?:currently unavailable\s*)?(?:add to compare\s*)?", "", raw_text, flags=re.I).strip()
    cleaned = re.split(r"\d+\.?\d*\s*\d*[\d,]*\s*ratings?|\d+\s*reviews?|₹", cleaned, flags=re.I)[0].strip()
    if len(cleaned) > 5:
        return cleaned

    return None


def parse_flipkart_search_html(html: str, max_results: int = 5) -> List[RawOffer]:
    soup = BeautifulSoup(html, "lxml")
    offers: List[RawOffer] = []
    seen_urls: set = set()

    for anchor in soup.select('a[href*="/p/"]'):
        if len(offers) >= max_results:
            break
        href = anchor.get("href", "")
        if not _is_product_url(href):
            continue
        url = urljoin(BASE_URL, href.split("?")[0])
        if url in seen_urls:
            continue

        card = _find_card_root(anchor)
        card_text = card.get_text(" ", strip=True)

        prices = _PRICE_PATTERN.findall(card_text)
        if not prices:
            continue
        price = parse_price(prices[0])
        if price is None:
            continue
        mrp = parse_price(prices[1]) if len(prices) > 1 else None
        if mrp is not None and mrp < price:
            mrp = None

        title = _extract_title(anchor, card)
        if not title:
            continue

        image_url: Optional[str] = None
        # Look across all images in card to find genuine product image (not badge or logo)
        for img_candidate in card.select("img"):
            cands = []
            srcset = img_candidate.get("srcset")
            if srcset:
                parts = [p.strip().split(" ")[0] for p in srcset.split(",") if p.strip()]
                if parts:
                    cands.append(parts[-1])
            src = img_candidate.get("src")
            if src:
                cands.append(src)
            data_src = img_candidate.get("data-src")
            if data_src:
                cands.append(data_src)

            for cand in cands:
                cand_clean = cand.strip()
                if cand_clean.startswith("//"):
                    cand_clean = "https:" + cand_clean
                if validate_image_url(cand_clean, store_id="flipkart"):
                    image_url = cand_clean
                    break
            if image_url:
                break

        availability = (
            Availability.OUT_OF_STOCK
            if "sold out" in card_text.lower()
            else Availability.IN_STOCK
        )

        seen_urls.add(url)
        offers.append(
            RawOffer(
                store_id="flipkart",
                store_name="Flipkart",
                source_title=title.strip(),
                url=url,
                raw_price=price,
                mrp=mrp,
                currency="INR",
                availability=availability,
                image_url=image_url,
                extraction_method=ExtractionMethod.FALLBACK_TEXT,  # heuristic, not a stable selector
            )
        )

    return offers


class FlipkartAdapter(BaseStoreAdapter):
    store_id = "flipkart"
    store_name = "Flipkart"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        params = {"q": query, "marketplace": "FLIPKART"}
        html, status = await base_scraper.fetch_html(
            SEARCH_URL,
            cache_prefix="flipkart_search",
            params=params,
            referer=BASE_URL,
        )

        if html is None:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.RATE_LIMITED, error_message="network error")
        if status != 200:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.BLOCKED, error_message=f"http {status}")
        if base_scraper.looks_blocked(html):
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.CAPTCHA, error_message="captcha/block page detected")

        try:
            offers = parse_flipkart_search_html(html, max_results=max_results)
        except Exception as e:  # pragma: no cover - defensive
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.PARSER_ERROR, error_message=str(e))

        if not offers:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.NO_RESULTS)

        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=offers)
