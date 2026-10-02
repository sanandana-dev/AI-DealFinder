"""
Product Detail Page (PDP) Extractors & Fetcher.
Extracts structured product data via JSON-LD, OpenGraph, and resilient CSS selectors.
Maintains strict provenance (OBSERVED | ESTIMATED | PREDICTED | UNAVAILABLE).
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from ..adapters.scrapers import base_scraper
from ..adapters.scrapers.price_utils import parse_price
from ..models import Availability, ExtractionMethod, RawOffer, utcnow

logger = logging.getLogger("dealfinder.product_page")


def _clean_text(el) -> Optional[str]:
    if not el:
        return None
    text = el.get_text(strip=True)
    return text if text else None


def _parse_digits(text: Optional[str]) -> Optional[int]:
    if not text:
        return None
    d = re.sub(r"[^\d]", "", text)
    return int(d) if d else None


def _parse_rating_float(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", text)
    if m:
        try:
            val = float(m.group(1))
            return val if 0.0 <= val <= 5.0 else None
        except ValueError:
            return None
    return None


def extract_json_ld(soup: BeautifulSoup) -> Dict[str, Any]:
    """Finds and parses schema.org Product or Offer JSON-LD structures."""
    for script in soup.find_all("script", type="application/ld+json"):
        if not script.string:
            continue
        try:
            data = json.loads(script.string.strip())
            # Handle list of items or single item
            items = data if isinstance(data, list) else [data]
            for item in items:
                if isinstance(item, dict):
                    # Check @type Product or inside @graph
                    item_type = str(item.get("@type", "")).lower()
                    if "product" in item_type:
                        return item
                    if "@graph" in item and isinstance(item["@graph"], list):
                        for g in item["@graph"]:
                            if "product" in str(g.get("@type", "")).lower():
                                return g
        except Exception:
            continue
    return {}


def parse_amazon_pdp(html: str, url: str) -> Optional[RawOffer]:
    """Parses Amazon.in PDP HTML with buy-box isolation."""
    soup = BeautifulSoup(html, "lxml")
    json_ld = extract_json_ld(soup)

    # 1. Title
    title = None
    title_el = soup.select_one("#productTitle") or soup.select_one("#title")
    if title_el:
        title = _clean_text(title_el)
    if not title and json_ld:
        title = json_ld.get("name")

    # 2. Main Buybox Price
    price = None
    price_el = (
        soup.select_one("#corePriceDisplay_desktop_feature_div span.a-price:not(.a-text-price) span.a-offscreen")
        or soup.select_one(".apexPriceToPay span.a-offscreen")
        or soup.select_one(".priceToPay span.a-offscreen")
        or soup.select_one("#priceblock_ourprice")
        or soup.select_one("#priceblock_dealprice")
        or soup.select_one("#price_inside_buybox")
    )
    if price_el:
        price = parse_price(_clean_text(price_el))

    if price is None and json_ld:
        offers_data = json_ld.get("offers")
        if isinstance(offers_data, list) and offers_data:
            offers_data = offers_data[0]
        if isinstance(offers_data, dict):
            p_val = offers_data.get("price")
            if p_val:
                try:
                    price = float(p_val)
                except ValueError:
                    price = parse_price(str(p_val))

    # 3. MRP (Struck-through price)
    mrp = None
    mrp_el = (
        soup.select_one("#corePriceDisplay_desktop_feature_div span.a-price.a-text-price span.a-offscreen")
        or soup.select_one(".basisPrice span.a-offscreen")
        or soup.select_one("span.a-price.a-text-price span.a-offscreen")
        or soup.select_one("#priceblock_ourprice_lbl + span")
    )
    if mrp_el:
        mrp = parse_price(_clean_text(mrp_el))

    # 4. Rating & Reviews
    rating = None
    rating_el = soup.select_one("#acrPopover .a-icon-alt") or soup.select_one("#averageCustomerReviews .a-icon-alt")
    if rating_el:
        rating = _parse_rating_float(_clean_text(rating_el))

    review_count = None
    rev_el = soup.select_one("#acrCustomerReviewText") or soup.select_one("#reviewSummary span")
    if rev_el:
        review_count = _parse_digits(_clean_text(rev_el))

    if json_ld and (rating is None or review_count is None):
        agg = json_ld.get("aggregateRating", {})
        if isinstance(agg, dict):
            if rating is None and "ratingValue" in agg:
                try:
                    rating = float(agg["ratingValue"])
                except Exception:
                    pass
            if review_count is None and "reviewCount" in agg:
                try:
                    review_count = int(agg["reviewCount"])
                except Exception:
                    pass

    # 5. Availability
    avail_el = soup.select_one("#availability")
    avail_text = _clean_text(avail_el).lower() if avail_el else ""
    if "currently unavailable" in avail_text or "out of stock" in avail_text:
        availability = Availability.OUT_OF_STOCK
    elif "order soon" in avail_text or "in stock" in avail_text or price is not None:
        availability = Availability.IN_STOCK
    else:
        availability = Availability.UNKNOWN

    # 6. Image
    img_el = soup.select_one("#landingImage") or soup.select_one("#imgBlkFront") or soup.select_one("#main-image")
    image_url = img_el.get("src") or img_el.get("data-old-hires") if img_el else None
    if not image_url and json_ld:
        img_data = json_ld.get("image")
        if isinstance(img_data, list) and img_data:
            image_url = img_data[0]
        elif isinstance(img_data, str):
            image_url = img_data

    # Extract ASIN from URL
    m_asin = re.search(r"/dp/([A-Z0-9]{10})", url)
    asin = m_asin.group(1) if m_asin else None

    # Seller Name
    seller_name = None
    seller_el = soup.select_one("#merchant-info") or soup.select_one("#sellerProfileTriggerId")
    if seller_el:
        s_txt = _clean_text(seller_el)
        if s_txt:
            seller_name = s_txt.split("Sold by")[-1].split("and Fulfilled by")[0].strip()

    if not title and price is None:
        return None

    return RawOffer(
        store_id="amazon_in",
        store_name="Amazon.in",
        source_title=title or "Amazon Product",
        url=url,
        raw_price=price,
        mrp=mrp,
        currency="INR",
        availability=availability,
        product_rating=rating,
        review_count=review_count,
        seller_name=seller_name,
        sku=asin,
        image_url=image_url,
        extraction_method=ExtractionMethod.STRUCTURED_DATA if json_ld else ExtractionMethod.CSS_SELECTOR,
        checked_at=utcnow(),
    )


def parse_flipkart_pdp(html: str, url: str) -> Optional[RawOffer]:
    """Parses Flipkart PDP HTML."""
    soup = BeautifulSoup(html, "lxml")
    json_ld = extract_json_ld(soup)

    # 1. Title
    title = None
    title_el = (
        soup.select_one("span.B_NuCI")
        or soup.select_one("h1._6EBuvT")
        or soup.select_one("span.VU-ZEz")
        or soup.select_one("h1")
    )
    if title_el:
        title = _clean_text(title_el)
    if not title and json_ld:
        title = json_ld.get("name")

    # 2. Price
    price = None
    price_el = (
        soup.select_one("div._30jeq3._16Jk6d")
        or soup.select_one("div.Nx9bqj.CxhGGd")
        or soup.select_one("div._30jeq3")
    )
    if price_el:
        price = parse_price(_clean_text(price_el))

    if price is None and json_ld:
        offers_data = json_ld.get("offers")
        if isinstance(offers_data, list) and offers_data:
            offers_data = offers_data[0]
        if isinstance(offers_data, dict) and "price" in offers_data:
            try:
                price = float(offers_data["price"])
            except ValueError:
                price = parse_price(str(offers_data["price"]))

    # 3. MRP
    mrp = None
    mrp_el = (
        soup.select_one("div._3I9_wc._2p6XDA")
        or soup.select_one("div.yRaY8j.A6\\+E6v")
        or soup.select_one("div._3I9_wc")
    )
    if mrp_el:
        mrp = parse_price(_clean_text(mrp_el))

    # 4. Rating & Reviews
    rating = None
    rating_el = soup.select_one("div._3LWZlK") or soup.select_one("div.XQDdHH")
    if rating_el:
        rating = _parse_rating_float(_clean_text(rating_el))

    review_count = None
    rev_el = soup.select_one("span._2_R_DZ span") or soup.select_one("span.Wphh3N")
    if rev_el:
        review_count = _parse_digits(_clean_text(rev_el))

    # 5. Availability
    avail_el = soup.select_one("div._16FRp0") or soup.select_one("div._2JC05C")
    avail_text = _clean_text(avail_el).lower() if avail_el else ""
    if "sold out" in avail_text or "currently unavailable" in avail_text:
        availability = Availability.OUT_OF_STOCK
    elif price is not None:
        availability = Availability.IN_STOCK
    else:
        availability = Availability.UNKNOWN

    # 6. Image
    img_el = (
        soup.select_one("img._396cs4._2amPTt")
        or soup.select_one("img.DByuf4")
        or soup.select_one("img._2r_T1I")
    )
    image_url = img_el.get("src") if img_el else None

    # Seller Name
    seller_name = None
    seller_el = soup.select_one("#sellerName") or soup.select_one("div._1RLviY")
    if seller_el:
        seller_name = _clean_text(seller_el)

    m_pid = re.search(r"[?&]pid=([a-zA-Z0-9]+)", url)
    pid = m_pid.group(1) if m_pid else None

    if not title and price is None:
        return None

    return RawOffer(
        store_id="flipkart",
        store_name="Flipkart",
        source_title=title or "Flipkart Product",
        url=url,
        raw_price=price,
        mrp=mrp,
        currency="INR",
        availability=availability,
        product_rating=rating,
        review_count=review_count,
        seller_name=seller_name,
        sku=pid,
        image_url=image_url,
        extraction_method=ExtractionMethod.STRUCTURED_DATA if json_ld else ExtractionMethod.CSS_SELECTOR,
        checked_at=utcnow(),
    )


def parse_croma_pdp(html: str, url: str) -> Optional[RawOffer]:
    """Parses Croma PDP HTML."""
    soup = BeautifulSoup(html, "lxml")
    json_ld = extract_json_ld(soup)

    # 1. Title
    title = None
    title_el = (
        soup.select_one("h1.pd-title")
        or soup.select_one("h1.pdp-title")
        or soup.select_one("h1")
    )
    if title_el:
        title = _clean_text(title_el)
    if not title and json_ld:
        title = json_ld.get("name")

    # 2. Price
    price = None
    price_el = (
        soup.select_one("span.amount")
        or soup.select_one("span.pdp-amount")
        or soup.select_one(".main-product-price span")
    )
    if price_el:
        price = parse_price(_clean_text(price_el))

    if price is None and json_ld:
        offers_data = json_ld.get("offers")
        if isinstance(offers_data, list) and offers_data:
            offers_data = offers_data[0]
        if isinstance(offers_data, dict) and "price" in offers_data:
            try:
                price = float(offers_data["price"])
            except ValueError:
                price = parse_price(str(offers_data["price"]))

    # 3. MRP
    mrp = None
    mrp_el = (
        soup.select_one("span.old-price")
        or soup.select_one("span.mrp")
        or soup.select_one(".strike-through")
    )
    if mrp_el:
        mrp = parse_price(_clean_text(mrp_el))

    # 4. Rating & Reviews
    rating = None
    rating_el = soup.select_one(".rating-stars") or soup.select_one(".pdp-rating")
    if rating_el:
        rating = _parse_rating_float(_clean_text(rating_el))

    review_count = None
    rev_el = soup.select_one(".rating-count")
    if rev_el:
        review_count = _parse_digits(_clean_text(rev_el))

    # 5. Availability
    avail_el = soup.select_one(".out-of-stock")
    if avail_el or "out of stock" in soup.get_text().lower()[:2000]:
        availability = Availability.OUT_OF_STOCK
    elif price is not None:
        availability = Availability.IN_STOCK
    else:
        availability = Availability.UNKNOWN

    # 6. Image
    img_el = soup.select_one("img.pdp-main-image") or soup.select_one("img.product-image")
    image_url = img_el.get("src") if img_el else None

    m_pid = re.search(r"/p/(\d+)", url)
    croma_id = m_pid.group(1) if m_pid else None

    if not title and price is None:
        return None

    return RawOffer(
        store_id="croma",
        store_name="Croma",
        source_title=title or "Croma Product",
        url=url,
        raw_price=price,
        mrp=mrp,
        currency="INR",
        availability=availability,
        product_rating=rating,
        review_count=review_count,
        seller_name="Croma",
        sku=croma_id,
        image_url=image_url,
        extraction_method=ExtractionMethod.STRUCTURED_DATA if json_ld else ExtractionMethod.CSS_SELECTOR,
        checked_at=utcnow(),
    )


async def fetch_and_extract_pdp(
    canonical_url: str,
    store_id: str,
    timeout: float = 10.0,
    use_cache: bool = True,
) -> tuple[Optional[RawOffer], str]:
    """
    Fetches PDP HTML using base_scraper and runs appropriate store parser.
    Returns (raw_offer_or_none, outcome_status: 'SUCCESS' | 'BLOCKED' | 'TIMEOUT' | 'PARSE_FAILED').
    """
    html, status = await base_scraper.fetch_html(
        canonical_url,
        cache_prefix="pdp",
        use_cache=use_cache,
        timeout=timeout,
        skip_delay=True,
    )

    if not html:
        if status == 408:
            return None, "TIMEOUT"
        return None, "BLOCKED" if status in (403, 429) else "PARSE_FAILED"

    if base_scraper.looks_blocked(html):
        return None, "BLOCKED"

    offer = None
    try:
        if store_id == "amazon_in":
            offer = parse_amazon_pdp(html, canonical_url)
        elif store_id == "flipkart":
            offer = parse_flipkart_pdp(html, canonical_url)
        elif store_id == "croma":
            offer = parse_croma_pdp(html, canonical_url)
    except Exception as e:
        logger.warning("[PDP] Parser error for %s (%s): %s", store_id, canonical_url, e)
        return None, "PARSE_FAILED"

    if offer:
        return offer, "SUCCESS"
    return None, "PARSE_FAILED"
