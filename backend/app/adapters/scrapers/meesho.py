"""
Real scraper adapter for Meesho (meesho.com).
Supports JSON-LD structured data, __NEXT_DATA__ script extraction, and CSS selector fallback.
"""
from __future__ import annotations

import json
import logging
import re
from typing import List, Optional
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from ...models import Availability, ExtractionMethod, RawOffer, ScrapeResult, StoreStatus
from ..base import BaseStoreAdapter
from . import base_scraper
from .price_utils import parse_price

logger = logging.getLogger("dealfinder.adapters.meesho")

BASE_URL = "https://www.meesho.com"


def _normalize_image_url(url: Optional[str]) -> Optional[str]:
    """Normalize extracted image URL, upgrading http:// to https:// and resolving protocol-relative URLs."""
    if not url or not isinstance(url, str):
        return None
    url = url.strip().replace('\\"', '').replace('\\/', '/').strip('"\'')
    if not url:
        return None
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://"):
        return "https://" + url[7:]
    return url


def parse_meesho_search_html(html: str, max_results: int = 10) -> List[RawOffer]:
    soup = BeautifulSoup(html, "lxml")
    offers: List[RawOffer] = []

    # 1. Check __NEXT_DATA__ script
    next_match = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>', html, re.DOTALL)
    if next_match:
        try:
            next_data = json.loads(next_match.group(1))
            page_props = next_data.get("props", {}).get("pageProps", {}) or {}
            initial_data = page_props.get("initialData", {}) or {}
            products = initial_data.get("products", []) or []
            if not products and "data" in initial_data:
                products = initial_data["data"].get("products", []) or []

            for p in products:
                if len(offers) >= max_results:
                    break
                name = p.get("name") or p.get("title")
                slug = p.get("slug") or p.get("product_id") or p.get("id")
                if not name or not slug:
                    continue

                price = float(p.get("price") or p.get("discounted_price") or 0)
                if price <= 0:
                    continue
                mrp = float(p.get("mrp") or p.get("original_price") or 0) if (p.get("mrp") or p.get("original_price")) else None

                p_url = f"{BASE_URL}/s/p/{slug}" if not str(slug).startswith("http") else str(slug)
                images = p.get("images", []) or []
                raw_img = images[0] if (images and isinstance(images, list)) else p.get("image")
                img_url = _normalize_image_url(raw_img)

                offers.append(
                    RawOffer(
                        store_id="meesho",
                        store_name="Meesho",
                        source_title=name,
                        url=p_url,
                        raw_price=price,
                        final_price=price,
                        mrp=mrp if (mrp and mrp > price) else None,
                        currency="INR",
                        availability=Availability.IN_STOCK,
                        image_url=img_url,
                        extraction_method=ExtractionMethod.STRUCTURED_DATA,
                    )
                )
        except Exception as e:
            logger.debug("Failed parsing __NEXT_DATA__ on Meesho: %s", e)

    if offers:
        return offers

    # 2. Check JSON-LD
    for script in soup.find_all("script", type="application/ld+json"):
        if len(offers) >= max_results:
            break
        try:
            data = json.loads(script.string or "{}")
            items = []
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict):
                if data.get("@type") == "ItemList":
                    items = data.get("itemListElement", [])
                elif data.get("@type") == "Product":
                    items = [data]

            for item in items:
                if len(offers) >= max_results:
                    break
                prod = item.get("item", item) if isinstance(item, dict) else None
                if not prod or not isinstance(prod, dict):
                    continue
                title = prod.get("name")
                url = prod.get("url")
                if not title or not url:
                    continue

                offers_data = prod.get("offers", {})
                price = None
                if isinstance(offers_data, dict):
                    price = float(offers_data.get("price", 0))
                elif isinstance(offers_data, list) and offers_data:
                    price = float(offers_data[0].get("price", 0))

                if not price or price <= 0:
                    continue

                product_url = urljoin(BASE_URL, url)
                image_url = prod.get("image")
                if isinstance(image_url, list) and image_url:
                    image_url = image_url[0]

                offers.append(
                    RawOffer(
                        store_id="meesho",
                        store_name="Meesho",
                        source_title=title,
                        url=product_url,
                        raw_price=price,
                        final_price=price,
                        mrp=None,
                        currency="INR",
                        availability=Availability.IN_STOCK,
                        image_url=image_url if isinstance(image_url, str) else None,
                        extraction_method=ExtractionMethod.STRUCTURED_DATA,
                    )
                )
        except Exception:
            continue

    if offers:
        return offers

    # 3. CSS Selector Fallback
    cards = soup.select("div[class*='ProductCard'], div[class*='ProductList'], div.Card__CardStyled")
    for card in cards:
        if len(offers) >= max_results:
            break
        try:
            link = card.find("a", href=True) or (card if card.name == "a" else None)
            if not link or not link.get("href"):
                continue
            product_url = urljoin(BASE_URL, link["href"])

            name_el = card.select_one("p[class*='Title'], p[class*='name'], h5, .title")
            title = name_el.get_text(strip=True) if name_el else ""
            if not title:
                continue

            price_el = card.select_one("h5[class*='Price'], span[class*='Price'], .price")
            if not price_el:
                continue
            price = parse_price(price_el.get_text())
            if not price or price <= 0:
                continue

            mrp_el = card.select_one("p[class*='Mrp'], span[class*='mrp'], strike")
            mrp = parse_price(mrp_el.get_text()) if mrp_el else None

            img_el = card.select_one("img")
            img_url = img_el.get("src") if img_el else None

            offers.append(
                RawOffer(
                    store_id="meesho",
                    store_name="Meesho",
                    source_title=title,
                    url=product_url,
                    raw_price=price,
                    final_price=price,
                    mrp=mrp if (mrp and mrp > price) else None,
                    currency="INR",
                    availability=Availability.IN_STOCK,
                    image_url=img_url,
                    extraction_method=ExtractionMethod.CSS_SELECTOR,
                )
            )
        except Exception:
            continue

    return offers


class MeeshoAdapter(BaseStoreAdapter):
    store_id = "meesho"
    store_name = "Meesho"

    async def search(self, query: str, max_results: int = 10) -> ScrapeResult:
        search_url = f"{BASE_URL}/search?q={quote(query.strip())}"

        html, status = await base_scraper.fetch_html(
            search_url,
            cache_prefix="meesho_search",
            referer=BASE_URL,
        )

        if html is None:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.RATE_LIMITED, error_message="network error")
        if status != 200:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.BLOCKED, error_message=f"http {status}")
        if base_scraper.looks_blocked(html):
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.CAPTCHA, error_message="blocked / captcha")

        try:
            offers = parse_meesho_search_html(html, max_results=max_results)
        except Exception as e:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.PARSER_ERROR, error_message=str(e))

        if not offers:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.NO_RESULTS)

        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=offers)

    async def get_price(self, url: str):
        pass
