"""
Real scraper adapter for Tata CLiQ (tatacliq.com).
Supports JSON-LD structured data extraction with CSS selector fallback.
"""
from __future__ import annotations

import json
import logging
from typing import List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ...models import Availability, ExtractionMethod, RawOffer, ScrapeResult, StoreStatus
from ...services.image_extractor import validate_image_url
from ..base import BaseStoreAdapter
from . import base_scraper
from .price_utils import parse_price

logger = logging.getLogger("dealfinder.adapters.tatacliq")

BASE_URL = "https://www.tatacliq.com"
SEARCH_URL = BASE_URL + "/search/"
SEARCH_BFF_URL = "https://searchbff.tatacliq.com/products/mpl/search"


def parse_tatacliq_searchbff_json(data: dict, max_results: int = 5) -> List[RawOffer]:
    offers: List[RawOffer] = []
    items = data.get("searchresult", [])
    if not isinstance(items, list):
        return offers

    for item in items:
        if len(offers) >= max_results:
            break
        if not isinstance(item, dict):
            continue
        title = item.get("productname") or item.get("productTitle")
        if not title:
            continue

        web_url = item.get("webURL")
        if not web_url:
            continue
        product_url = urljoin(BASE_URL, web_url)

        price_data = item.get("price") or {}
        selling_price = None
        mrp_price = None

        if isinstance(price_data, dict):
            selling_obj = price_data.get("sellingPrice")
            if isinstance(selling_obj, dict):
                selling_price = float(selling_obj.get("doubleValue") or 0.0)
            elif isinstance(selling_obj, (int, float)):
                selling_price = float(selling_obj)

            mrp_obj = price_data.get("mrpPrice")
            if isinstance(mrp_obj, dict):
                mrp_price = float(mrp_obj.get("doubleValue") or 0.0)
            elif isinstance(mrp_obj, (int, float)):
                mrp_price = float(mrp_obj)

        if not selling_price or selling_price <= 0:
            continue

        if mrp_price is not None and mrp_price < selling_price:
            mrp_price = None

        raw_img = item.get("imageURL")
        image_url = None
        if raw_img and isinstance(raw_img, str):
            if raw_img.startswith("//"):
                raw_img = "https:" + raw_img
            elif not raw_img.startswith("http"):
                raw_img = urljoin(BASE_URL, raw_img)
            if validate_image_url(raw_img, store_id="tatacliq"):
                image_url = raw_img

        in_stock = item.get("inStockFlag")
        availability = Availability.IN_STOCK if in_stock is not False else Availability.OUT_OF_STOCK

        rating = None
        avg_r = item.get("averageRating")
        if avg_r is not None:
            try:
                rating = float(avg_r)
            except (ValueError, TypeError):
                rating = None

        review_count = None
        rev_c = item.get("totalNoOfReviews") or item.get("ratingCount")
        if rev_c is not None:
            try:
                review_count = int(rev_c)
            except (ValueError, TypeError):
                review_count = None

        sku = item.get("productId") or item.get("styleCode")

        offers.append(
            RawOffer(
                store_id="tatacliq",
                store_name="Tata CLiQ",
                source_title=title.strip(),
                url=product_url,
                raw_price=selling_price,
                mrp=mrp_price,
                currency="INR",
                availability=availability,
                rating=rating,
                product_rating=rating,
                review_count=review_count,
                sku=str(sku) if sku else None,
                image_url=image_url,
                extraction_method=ExtractionMethod.STRUCTURED_DATA,
            )
        )
    return offers


def parse_tatacliq_search_html(html: str, max_results: int = 5) -> List[RawOffer]:
    soup = BeautifulSoup(html, "lxml")
    offers: List[RawOffer] = []

    # 1. First try JSON-LD structured data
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
                        store_id="tatacliq",
                        store_name="Tata CLiQ",
                        source_title=title,
                        url=product_url,
                        raw_price=price,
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

    # 2. CSS Selectors Fallback
    cards = soup.select(
        "div.ProductModule__base, div.Grid__element, div.ProductDescription__content, "
        "div[class*='ProductCard'], div[class*='productCard']"
    )

    if not cards:
        cards = soup.select("div:has(> a[href*='/p-'])")

    for card in cards:
        if len(offers) >= max_results:
            break
        try:
            title_el = (
                card.select_one("h2")
                or card.select_one("h3")
                or card.select_one("div.ProductDescription__title")
                or card.select_one("[class*='title']")
            )
            title = title_el.get_text(strip=True) if title_el else ""
            if not title:
                continue

            link_el = card.select_one("a[href*='/p-']") or card.select_one("a[href]")
            if not link_el or not link_el.get("href"):
                continue
            raw_url = link_el["href"]
            product_url = urljoin(BASE_URL, raw_url)

            price_el = (
                card.select_one("h3.ProductDescription__price")
                or card.select_one("[class*='price']")
                or card.select_one("span.amount")
            )
            price = parse_price(price_el.get_text(strip=True)) if price_el else None
            if price is None or price <= 0:
                continue

            mrp_el = card.select_one("[class*='actualPrice']") or card.select_one("del")
            mrp = parse_price(mrp_el.get_text(strip=True)) if mrp_el else None
            if mrp and mrp < price:
                mrp = None

            img_el = card.select_one(".ProductImage__image") or card.select_one("img[src*='tatacliq']") or card.select_one("img[src]") or card.select_one("img[data-src]")
            image_url = None
            if img_el:
                raw_img = img_el.get("src") or img_el.get("data-src")
                if raw_img and not raw_img.startswith("http"):
                    raw_img = urljoin(BASE_URL, raw_img)
                if validate_image_url(raw_img, store_id="tatacliq"):
                    image_url = raw_img

            offers.append(
                RawOffer(
                    store_id="tatacliq",
                    store_name="Tata CLiQ",
                    source_title=title,
                    url=product_url,
                    raw_price=price,
                    mrp=mrp,
                    currency="INR",
                    availability=Availability.IN_STOCK,
                    image_url=image_url,
                    extraction_method=ExtractionMethod.CSS_SELECTOR,
                )
            )
        except Exception:
            continue

    return offers


class TataCliqAdapter(BaseStoreAdapter):
    store_id = "tatacliq"
    store_name = "Tata CLiQ"

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        # 1. Primary: SearchBFF API used by Tata CLiQ Web app
        bff_params = {
            "searchText": f"{query}:relevance",
            "isKeywordRedirect": "false",
            "isKeywordRedirectEnabled": "false",
            "channel": "WEB",
            "isMDE": "true",
        }
        raw_res, status = await base_scraper.fetch_html(
            SEARCH_BFF_URL,
            cache_prefix="tatacliq_bff_search",
            params=bff_params,
            referer=BASE_URL,
        )

        if raw_res and status == 200:
            try:
                data = json.loads(raw_res)
                if isinstance(data, dict) and data.get("searchresult"):
                    offers = parse_tatacliq_searchbff_json(data, max_results=max_results)
                    if offers:
                        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=offers)
            except Exception:
                pass

        # 2. Fallback: Search HTML page
        params = {"searchCategory": "all", "text": query}
        html, status = await base_scraper.fetch_html(
            SEARCH_URL,
            cache_prefix="tatacliq_search",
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
            offers = parse_tatacliq_search_html(html, max_results=max_results)
        except Exception as e:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.PARSER_ERROR, error_message=str(e))

        if not offers:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.NO_RESULTS)

        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=offers)
