"""
Real scraper adapter for Myntra (myntra.com).
Supports JSON-LD structured data, window.__myx script parsing, and CSS selector fallback.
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

logger = logging.getLogger("dealfinder.adapters.myntra")

BASE_URL = "https://www.myntra.com"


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


def parse_myntra_search_html(html: str, max_results: int = 10) -> List[RawOffer]:
    soup = BeautifulSoup(html, "lxml")
    offers: List[RawOffer] = []

    # 1. Try window.__myx script object which contains searchData
    myx_match = re.search(r"window\.__myx\s*=\s*({.+?});?</script>", html, re.DOTALL)
    if myx_match:
        try:
            myx_data = json.loads(myx_match.group(1))
            search_data = myx_data.get("searchData", {}) or {}
            products = search_data.get("results", {}).get("products", []) or []
            for p in products:
                if len(offers) >= max_results:
                    break
                p_name = p.get("productName") or p.get("product")
                brand = p.get("brand") or ""
                title = f"{brand} {p_name}".strip() if brand and p_name and brand.lower() not in p_name.lower() else (p_name or brand)
                landing_page = p.get("landingPageUrl")
                if not title or not landing_page:
                    continue

                price = float(p.get("price") or 0)
                mrp = float(p.get("mrp") or 0) if p.get("mrp") else None
                if price <= 0:
                    continue

                full_url = urljoin(BASE_URL, landing_page)
                img = _normalize_image_url(p.get("searchImage") or p.get("image"))

                offers.append(
                    RawOffer(
                        store_id="myntra",
                        store_name="Myntra",
                        source_title=title,
                        url=full_url,
                        raw_price=price,
                        final_price=price,
                        mrp=mrp if (mrp and mrp > price) else None,
                        currency="INR",
                        availability=Availability.IN_STOCK,
                        image_url=img,
                        extraction_method=ExtractionMethod.STRUCTURED_DATA,
                    )
                )
        except Exception as e:
            logger.debug("Failed parsing window.__myx on Myntra: %s", e)

    if offers:
        return offers

    # 2. Try JSON-LD structured data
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
                raw_img = prod.get("image")
                if isinstance(raw_img, list) and raw_img:
                    raw_img = raw_img[0]
                image_url = _normalize_image_url(raw_img) if isinstance(raw_img, str) else None

                offers.append(
                    RawOffer(
                        store_id="myntra",
                        store_name="Myntra",
                        source_title=title,
                        url=product_url,
                        raw_price=price,
                        final_price=price,
                        mrp=None,
                        currency="INR",
                        availability=Availability.IN_STOCK,
                        image_url=image_url,
                        extraction_method=ExtractionMethod.STRUCTURED_DATA,
                    )
                )
        except Exception:
            continue

    if offers:
        return offers

    # 3. CSS Selector Fallback
    cards = soup.select("li.product-base, div.product-base, div.product-productMetaInfo")
    for card in cards:
        if len(offers) >= max_results:
            break
        try:
            link = card.find("a", href=True) or (card if card.name == "a" else None)
            if not link or not link.get("href"):
                continue
            product_url = urljoin(BASE_URL, link["href"])

            brand_el = card.select_one("h3.product-brand, .product-brand")
            brand = brand_el.get_text(strip=True) if brand_el else ""

            title_el = card.select_one("h4.product-product, .product-product, .product-title")
            p_title = title_el.get_text(strip=True) if title_el else ""

            title = f"{brand} {p_title}".strip() if brand and p_title else (p_title or brand)
            if not title:
                continue

            price_el = card.select_one("span.product-discountedPrice, div.product-price > span, .product-price")
            if not price_el:
                continue
            price = parse_price(price_el.get_text())
            if not price or price <= 0:
                continue

            mrp_el = card.select_one("span.product-strike, .product-strike")
            mrp = parse_price(mrp_el.get_text()) if mrp_el else None

            img_el = card.select_one("img.img-responsive, img")
            raw_img_src = img_el.get("src") or img_el.get("data-src") if img_el else None
            img_url = _normalize_image_url(raw_img_src)

            offers.append(
                RawOffer(
                    store_id="myntra",
                    store_name="Myntra",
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


class MyntraAdapter(BaseStoreAdapter):
    store_id = "myntra"
    store_name = "Myntra"

    async def search(self, query: str, max_results: int = 10) -> ScrapeResult:
        query_slug = quote(query.strip().replace(" ", "-"))
        search_url = f"{BASE_URL}/{query_slug}?rawQuery={quote(query.strip())}"

        html, status = await base_scraper.fetch_html(
            search_url,
            cache_prefix="myntra_search",
            referer=BASE_URL,
        )

        if html is None:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.RATE_LIMITED, error_message="network error")
        if status != 200:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.BLOCKED, error_message=f"http {status}")
        if base_scraper.looks_blocked(html):
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.CAPTCHA, error_message="blocked / captcha")

        try:
            offers = parse_myntra_search_html(html, max_results=max_results)
        except Exception as e:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.PARSER_ERROR, error_message=str(e))

        if not offers:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.NO_RESULTS)

        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=offers)

    async def get_price(self, url: str):
        pass
