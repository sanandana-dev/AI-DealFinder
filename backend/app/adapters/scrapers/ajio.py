"""
Real scraper adapter for AJIO (ajio.com).
Supports JSON-LD structured data, preloaded state extraction, and CSS selector fallback.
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

logger = logging.getLogger("dealfinder.adapters.ajio")

BASE_URL = "https://www.ajio.com"


def parse_ajio_search_html(html: str, max_results: int = 10) -> List[RawOffer]:
    soup = BeautifulSoup(html, "lxml")
    offers: List[RawOffer] = []

    # 1. Check window.__PRELOADED_STATE__
    state_data = None
    if "window.__PRELOADED_STATE__" in html:
        try:
            start_idx = html.find("window.__PRELOADED_STATE__")
            eq_idx = html.find("=", start_idx)
            if eq_idx != -1:
                brace_idx = html.find("{", eq_idx)
                script_end = html.find("</script>", brace_idx)
                if brace_idx != -1 and script_end != -1:
                    raw_json = html[brace_idx:script_end].strip().rstrip(";")
                    state_data = json.loads(raw_json)
        except Exception:
            pass
    if not state_data:
        state_match = re.search(r"window\.__PRELOADED_STATE__\s*=\s*({.+?});?</script>", html, re.DOTALL)
        if state_match:
            try:
                state_data = json.loads(state_match.group(1))
            except Exception:
                pass

    if state_data:
        try:
            grid = state_data.get("grid", {}) or {}
            entities = grid.get("entities", {}) or {}
            products = entities.get("products") if (isinstance(entities, dict) and "products" in entities) else entities
            for pid, p in (products.items() if isinstance(products, dict) else []):
                if not isinstance(p, dict):
                    continue
                if len(offers) >= max_results:
                    break
                p_name = p.get("name")
                brand = p.get("fnlColorVariantData", {}).get("brandName") or p.get("brandName") or ""
                title = f"{brand} {p_name}".strip() if brand and p_name and brand.lower() not in p_name.lower() else (p_name or brand)
                url_slug = p.get("url")
                if not title or not url_slug:
                    continue

                price_data = p.get("price", {}) or {}
                price = float(price_data.get("value") or 0)
                if price <= 0:
                    continue
                mrp_data = p.get("wasPriceData", {}) or {}
                mrp = float(mrp_data.get("value") or 0) if mrp_data.get("value") else None

                full_url = urljoin(BASE_URL, url_slug)
                images = p.get("images", []) or []
                img_url = images[0].get("url") if images and isinstance(images[0], dict) else None

                offers.append(
                    RawOffer(
                        store_id="ajio",
                        store_name="AJIO",
                        source_title=title,
                        url=full_url,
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
            logger.debug("Failed parsing __PRELOADED_STATE__ on AJIO: %s", e)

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
                        store_id="ajio",
                        store_name="AJIO",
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
    cards = soup.select("div.item, div.preview, a.rilrtl-products-list__link, div[class*='item-base']")
    for card in cards:
        if len(offers) >= max_results:
            break
        try:
            link = card if card.name == "a" else card.find("a", href=True)
            if not link or not link.get("href"):
                continue
            product_url = urljoin(BASE_URL, link["href"])

            brand_el = card.select_one("div.brand, .brand")
            brand = brand_el.get_text(strip=True) if brand_el else ""

            name_el = card.select_one("div.name, .name, .title")
            name = name_el.get_text(strip=True) if name_el else ""

            title = f"{brand} {name}".strip() if brand and name else (name or brand)
            if not title:
                continue

            price_el = card.select_one("span.price, .price, .offer-price")
            if not price_el:
                continue
            price = parse_price(price_el.get_text())
            if not price or price <= 0:
                continue

            mrp_el = card.select_one("span.orginal-price, .original-price, strike")
            mrp = parse_price(mrp_el.get_text()) if mrp_el else None

            img_el = card.select_one("img.rilrtl-lazy-img, img")
            img_url = img_el.get("src") or img_el.get("data-src") if img_el else None

            offers.append(
                RawOffer(
                    store_id="ajio",
                    store_name="AJIO",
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


class AjioAdapter(BaseStoreAdapter):
    store_id = "ajio"
    store_name = "AJIO"

    async def search(self, query: str, max_results: int = 10) -> ScrapeResult:
        search_url = f"{BASE_URL}/search/?text={quote(query.strip())}"

        html, status = await base_scraper.fetch_html(
            search_url,
            cache_prefix="ajio_search",
            referer=BASE_URL,
        )

        if html is None:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.RATE_LIMITED, error_message="network error")
        if status != 200:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.BLOCKED, error_message=f"http {status}")
        if base_scraper.looks_blocked(html):
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.CAPTCHA, error_message="blocked / captcha")

        try:
            offers = parse_ajio_search_html(html, max_results=max_results)
        except Exception as e:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.PARSER_ERROR, error_message=str(e))

        if not offers:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.NO_RESULTS)

        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=offers)

    async def get_price(self, url: str):
        pass
