"""
Real scraper adapter for Croma.com search results.
Pure parse function separated from fetch for unit testability without network.
"""
from __future__ import annotations

import logging
from typing import List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ...models import Availability, ExtractionMethod, RawOffer, ScrapeResult, StoreStatus
from ...services.image_extractor import validate_image_url
from ..base import BaseStoreAdapter
from . import base_scraper
from .price_utils import parse_price

logger = logging.getLogger("dealfinder.adapters.croma")

BASE_URL = "https://www.croma.com"
SEARCH_URL = BASE_URL + "/searchB"


def parse_croma_search_html(html: str, max_results: int = 5) -> List[RawOffer]:
    soup = BeautifulSoup(html, "lxml")
    offers: List[RawOffer] = []

    # Select product item cards
    cards = soup.select(
        "li.product-item, div.product-item, div.cp-product, div.product-card, "
        "ul.product-list > li, div[data-testid='product-card'], div.plp-card"
    )

    # Fallback to links with product path if specific card wrappers are missing
    if not cards:
        cards = soup.select("div:has(> a[href*='/p/'])")

    for card in cards:
        if len(offers) >= max_results:
            break
        try:
            # Title
            title_el = (
                card.select_one("h3.product-title")
                or card.select_one("h3")
                or card.select_one("h2.product-title")
                or card.select_one("h2")
                or card.select_one("a.product-title")
                or card.select_one(".product-info a")
            )
            title = title_el.get_text(strip=True) if title_el else ""
            if not title:
                continue

            # Link
            link_el = card.select_one("a[href*='/p/']") or card.select_one("a[href]")
            if not link_el or not link_el.get("href"):
                continue
            raw_url = link_el["href"]
            product_url = urljoin(BASE_URL, raw_url)
            if "croma.com" not in product_url:
                product_url = f"{BASE_URL}{raw_url}" if raw_url.startswith("/") else f"{BASE_URL}/{raw_url}"

            # Price
            price_el = (
                card.select_one("span.amount")
                or card.select_one("span.new-price")
                or card.select_one(".plp-srp-new-price")
                or card.select_one("[data-testid='new-price']")
                or card.select_one("span.price")
            )
            price = parse_price(price_el.get_text(strip=True)) if price_el else None
            if price is None or price <= 0:
                continue

            # MRP
            mrp_el = (
                card.select_one("span.old-price")
                or card.select_one("span.mrp")
                or card.select_one(".plp-srp-old-price")
                or card.select_one("span.strike")
                or card.select_one("del")
            )
            mrp = parse_price(mrp_el.get_text(strip=True)) if mrp_el else None
            if mrp and mrp < price:
                mrp = None

            # Image
            img_el = card.select_one("img[src*='croma']") or card.select_one("picture img") or card.select_one("img[src]") or card.select_one("img[data-src]")
            image_url = None
            if img_el:
                raw_img = img_el.get("src") or img_el.get("data-src")
                if raw_img and not raw_img.startswith("http"):
                    raw_img = urljoin(BASE_URL, raw_img)
                if validate_image_url(raw_img, store_id="croma"):
                    image_url = raw_img

            # Availability
            availability = Availability.IN_STOCK
            card_text = card.get_text().lower()
            if "out of stock" in card_text or "sold out" in card_text or "currently unavailable" in card_text:
                availability = Availability.OUT_OF_STOCK

            offers.append(
                RawOffer(
                    store_id="croma",
                    store_name="Croma",
                    source_title=title,
                    url=product_url,
                    raw_price=price,
                    mrp=mrp,
                    currency="INR",
                    availability=availability,
                    image_url=image_url,
                    extraction_method=ExtractionMethod.CSS_SELECTOR,
                )
            )
        except Exception:
            continue

    return offers


class CromaAdapter(BaseStoreAdapter):
    store_id = "croma"
    store_name = "Croma"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        params = {"q": f"{query}:relevance", "text": query}
        html, status = await base_scraper.fetch_html(
            SEARCH_URL,
            cache_prefix="croma_search",
            params=params,
            referer=BASE_URL,
        )

        if html is None:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.RATE_LIMITED, error_message="network error")
        if status != 200:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.BLOCKED, error_message=f"http {status}")
        if base_scraper.looks_blocked(html):
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.CAPTCHA, error_message="blocked / captcha")

        try:
            offers = parse_croma_search_html(html, max_results=max_results)
        except Exception as e:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.PARSER_ERROR, error_message=str(e))

        if not offers:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.NO_RESULTS)

        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=offers)
