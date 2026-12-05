"""
Real scraper adapter for amazon.in search results.

Split deliberately into fetch (network) vs parse (pure function) so the
parsing logic can be unit-tested against a saved HTML fixture without
needing live network access — see tests/test_scrapers.py.

Selector notes (as of when this was written): Amazon's search result markup
uses `div[data-component-type="s-search-result"]` as the per-item
container. This WILL drift over time; when it does, update the CSS
selectors below — nothing else in the pipeline needs to change.

URL handling: product links are normalized to the canonical
https://www.amazon.in/dp/{ASIN} form — shorter, stable, no tracking params.
If no ASIN is found, the raw link (stripped of ref= params) is kept instead.
"""
from __future__ import annotations

import re
from typing import List, Optional
from urllib.parse import parse_qs, urljoin, urlencode, urlparse, urlunparse

from bs4 import BeautifulSoup

from ...models import Availability, ExtractionMethod, RawOffer, ScrapeResult, StoreStatus
from ...services.image_extractor import validate_image_url
from ..base import BaseStoreAdapter
from . import base_scraper
from .price_utils import parse_price

BASE_URL = "https://www.amazon.in"
SEARCH_URL = BASE_URL + "/s"
_ASIN_IN_PATH = re.compile(r"/dp/([A-Z0-9]{10})")


def _clean_amazon_url(raw_href: str, asin: Optional[str]) -> str:
    """Return a clean canonical product URL.

    Prefer the /dp/ASIN form; fall back to the href stripped of tracking params.
    """
    if asin:
        return f"{BASE_URL}/dp/{asin}"
    # Strip ref=, psc=, etc. — keep only the path
    parsed = urlparse(urljoin(BASE_URL, raw_href))
    # If path already contains /dp/<ASIN>, use that
    m = _ASIN_IN_PATH.search(parsed.path)
    if m:
        return f"{BASE_URL}/dp/{m.group(1)}"
    # Last resort: just the path with no query string
    return urlunparse(parsed._replace(query="", fragment=""))


def parse_amazon_search_html(html: str, max_results: int = 5) -> List[RawOffer]:
    soup = BeautifulSoup(html, "lxml")
    offers: List[RawOffer] = []

    for card in soup.select('div[data-component-type="s-search-result"]'):
        if len(offers) >= max_results:
            break
        try:
            # --- Title ---
            title_el = (
                card.select_one("div.s-title-instructions-style h2 a span")
                or card.select_one("div.s-title-instructions-style a span")
                or card.select_one("div.s-title-instructions-style a")
                or card.select_one("[data-cy='title-recipe'] h2 a span")
                or card.select_one("[data-cy='title-recipe'] a")
                or card.select_one("h2 a span")
                or card.select_one("h2 span")
                or card.select_one("h2 a")
                or card.select_one("h2")
            )
            title = title_el.get_text(strip=True) if title_el else ""
            # If extracted title is very short (e.g. brand only like 'Nilkamal'), find full title link
            if len(title) < 15:
                for alt_a in card.select("div.s-title-instructions-style a, [data-cy='title-recipe'] a"):
                    alt_txt = alt_a.get_text(" ", strip=True)
                    if len(alt_txt) > len(title) and "stars" not in alt_txt.lower() and "₹" not in alt_txt:
                        title = alt_txt
                        break
            if not title:
                continue

            # --- Link / ASIN ---
            link_el = card.select_one("h2 a") or card.select_one("a.a-link-normal[href*='/dp/']")
            if not link_el or not link_el.get("href"):
                continue
            raw_href = link_el["href"]
            asin = card.get("data-asin") or None

            url = _clean_amazon_url(raw_href, asin)

            # Sanity check: only keep real Amazon product pages
            if "amazon.in" not in url:
                continue

            # --- Prices ---
            # Current price: .a-price that does NOT have a-text-price (which is the struck-through MRP)
            # We try the more specific selector first, then fall back.
            price_el = card.select_one("span.a-price:not(.a-text-price) > span.a-offscreen")
            if not price_el:
                # Broader fallback: grab all .a-offscreen from .a-price elements and take the
                # one from the element that is NOT also a-text-price
                for candidate in card.select("span.a-price > span.a-offscreen"):
                    parent = candidate.parent
                    if "a-text-price" not in (parent.get("class") or []):
                        price_el = candidate
                        break
            price = parse_price(price_el.get_text(strip=True)) if price_el else None
            if price is None:
                continue  # no confident price → skip

            # MRP: the .a-price with a-text-price class (struck-through original price)
            mrp_el = card.select_one("span.a-price.a-text-price > span.a-offscreen")
            mrp = parse_price(mrp_el.get_text(strip=True)) if mrp_el else None

            # Sanity: MRP must be >= current price
            if mrp is not None and mrp < price:
                mrp = None

            # --- Image ---
            image_el = card.select_one("img.s-image") or card.select_one("img[src*='media-amazon']")
            raw_img = image_el.get("src") if image_el else None
            image_url: Optional[str] = raw_img if validate_image_url(raw_img, store_id="amazon_in") else None

            # --- Rating ---
            rating: Optional[float] = None
            rating_el = card.select_one("span.a-icon-alt")
            if rating_el:
                rtxt = rating_el.get_text(strip=True)
                try:
                    rating = float(rtxt.split(" ")[0])
                except (ValueError, IndexError):
                    rating = None

            # --- Review Count ---
            review_count: Optional[int] = None
            review_el = card.select_one("span.a-size-base.s-underline-text, [data-csa-c-slot-id='ratings-count'] span, a[href*='#customerReviews'] span")
            if review_el:
                rev_digits = re.sub(r"[^\d]", "", review_el.get_text(strip=True))
                if rev_digits:
                    try:
                        review_count = int(rev_digits)
                    except ValueError:
                        review_count = None

            # --- Availability ---
            card_text_lower = card.get_text(" ").lower()
            availability = (
                Availability.OUT_OF_STOCK
                if "currently unavailable" in card_text_lower
                else Availability.IN_STOCK
            )

            # --- Seller ---
            seller_name: Optional[str] = None
            seller_el = card.select_one("span.a-size-small.a-color-secondary")
            if seller_el:
                stxt = seller_el.get_text(" ", strip=True)
                if "sold by" in stxt.lower():
                    seller_name = stxt.split(":", 1)[-1].strip() or None

            offers.append(
                RawOffer(
                    store_id="amazon_in",
                    store_name="Amazon.in",
                    source_title=title,
                    url=url,
                    raw_price=price,
                    mrp=mrp,
                    currency="INR",
                    availability=availability,
                    seller_name=seller_name,
                    seller_rating=None,
                    rating=rating,
                    product_rating=rating,
                    review_count=review_count,
                    sku=asin,
                    image_url=image_url,
                    extraction_method=ExtractionMethod.CSS_SELECTOR,
                )
            )
        except Exception:
            # One malformed card must never take down the whole batch.
            continue

    return offers


class AmazonInAdapter(BaseStoreAdapter):
    store_id = "amazon_in"
    store_name = "Amazon.in"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        params = {"k": query, "ref": "nb_sb_noss"}
        html, status = await base_scraper.fetch_html(
            SEARCH_URL,
            cache_prefix="amazon_search",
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
            offers = parse_amazon_search_html(html, max_results=max_results)
        except Exception as e:  # pragma: no cover - defensive
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.PARSER_ERROR, error_message=str(e))

        if not offers:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.NO_RESULTS)

        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=offers)
