"""
Retailer Product Image Extraction & Validation Service.

Extracts real product images from retailer product pages or search results
following strict priority:
1. JSON-LD structured data (Product -> image)
2. OpenGraph (<meta property="og:image">)
3. Twitter Card (<meta name="twitter:image">)
4. Retailer-specific primary product image selectors

Enforces validation to reject:
- Logos, banners, advertisements, icons, tracking pixels (1x1, spacer)
- SVG placeholders / data URIs
- Invalid or non-image URLs
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .. import db

logger = logging.getLogger("dealfinder.image_extractor")

# Known retailer image CDN hostnames / domain patterns
TRUSTED_IMAGE_DOMAINS = (
    "media-amazon.com",
    "ssl-images-amazon.com",
    "images-amazon.com",
    "flixcart.com",
    "sdlcdn.com",
    "croma.com",
    "tatacliq.com",
    "reliancedigital.in",
    "desidime.com",
    "tatadigital.com",
    "myntassets.com",
    "ajio.com",
    "meesho.com",
)

# Reject words indicating banners, logos, badges, tracking pixels
REJECT_KEYWORDS = (
    "logo",
    "banner",
    "advertisement",
    "ad-unit",
    "ad_unit",
    "adunit",
    "favicon",
    "tracking_pixel",
    "tracking-pixel",
    "spacer",
    "1x1",
    "badge",
    "placeholder",
    "default-image",
    "deal-default.svg",
    "sprite",
    "icon-",
    "loading.gif",
    "spinner",
    "empty.gif",
    "fk-header",
    "fa_8e46ec.png",  # Flipkart assured badge
    "plus-brand",
)

_TRACKING_PIXEL_RE = re.compile(
    r"\b(?:tracking[-_]?pixel|pixel\.gif|pixel\.png|1x1[-_]?pixel)\b|/(?:pixel|tracking)\.(?:gif|png|jpe?g)",
    re.I,
)


def validate_image_url(url: Optional[str], store_id: Optional[str] = None) -> bool:
    """Validate that a URL points to an authentic product image."""
    if not url or not isinstance(url, str):
        return False

    url_str = url.strip()
    if not url_str:
        return False

    # Must be http/https URL, reject data URIs or javascript
    if not (url_str.startswith("http://") or url_str.startswith("https://")):
        return False

    lowered = url_str.lower()

    # Reject SVGs and known placeholder patterns
    if lowered.endswith(".svg") or ".svg?" in lowered:
        return False

    try:
        parsed = urlparse(url_str)
        host = (parsed.netloc or "").lower().split(":")[0]
        if not host:
            return False
    except Exception:
        return False

    is_trusted = any(host == d or host.endswith("." + d) for d in TRUSTED_IMAGE_DOMAINS)
    if is_trusted:
        # For hosts in TRUSTED_IMAGE_DOMAINS reject only explicit known-bad assets
        bad_assets = ("fa_8e46ec", "plus-brand", "fk-header", ".svg", "deal-default.svg")
        if any(bad in lowered for bad in bad_assets):
            return False
    else:
        # Check tracking pixel regex
        if _TRACKING_PIXEL_RE.search(lowered):
            return False
        # Check against full reject patterns for untrusted hosts
        for kw in REJECT_KEYWORDS:
            if kw in lowered:
                return False

    # Ensure URL is reasonably formatted
    if len(url_str) < 12:
        return False

    return True


def _clean_url(url: str, base_url: str = "") -> Optional[str]:
    """Clean and absolutize an image candidate URL."""
    if not url or not isinstance(url, str):
        return None
    url = url.strip()
    if not url:
        return None

    # Strip enclosing quotes or escaped slashes
    url = url.replace('\\"', '').replace('\\/', '/').strip('"\'')

    if url.startswith("//"):
        url = "https:" + url
    elif url.startswith("http://"):
        url = "https://" + url[7:]
    elif url.startswith("/") and base_url:
        url = urljoin(base_url, url)

    return url if validate_image_url(url) else None


class BaseImageExtractor:
    """Base class for retailer-specific image extraction."""
    store_id: str = "generic"

    def extract_from_json_ld(self, soup: BeautifulSoup, base_url: str = "") -> Optional[str]:
        """Priority 1: Extract from JSON-LD schema.org Product."""
        scripts = soup.find_all("script", type="application/ld+json")
        for script in scripts:
            try:
                raw_text = script.string or script.get_text()
                if not raw_text:
                    continue
                data = json.loads(raw_text.strip())

                candidates = []
                if isinstance(data, list):
                    candidates = data
                elif isinstance(data, dict):
                    if "@graph" in data and isinstance(data["@graph"], list):
                        candidates = data["@graph"]
                    else:
                        candidates = [data]

                for item in candidates:
                    if not isinstance(item, dict):
                        continue
                    item_type = item.get("@type", "")
                    if "Product" in item_type or item.get("image"):
                        img = item.get("image")
                        if isinstance(img, str):
                            clean = _clean_url(img, base_url)
                            if clean:
                                return clean
                        elif isinstance(img, list) and img:
                            for sub in img:
                                if isinstance(sub, str):
                                    clean = _clean_url(sub, base_url)
                                    if clean:
                                        return clean
                                elif isinstance(sub, dict) and (sub.get("url") or sub.get("contentUrl")):
                                    clean = _clean_url(sub.get("url") or sub.get("contentUrl"), base_url)
                                    if clean:
                                        return clean
                        elif isinstance(img, dict) and (img.get("url") or img.get("contentUrl")):
                            clean = _clean_url(img.get("url") or img.get("contentUrl"), base_url)
                            if clean:
                                return clean
            except Exception:
                continue
        return None

    def extract_from_opengraph(self, soup: BeautifulSoup, base_url: str = "") -> Optional[str]:
        """Priority 2: Extract OpenGraph image meta tag."""
        tag = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "og:image"})
        if tag and tag.get("content"):
            clean = _clean_url(tag["content"], base_url)
            if clean:
                return clean
        return None

    def extract_from_twitter(self, soup: BeautifulSoup, base_url: str = "") -> Optional[str]:
        """Priority 3: Extract Twitter image meta tag."""
        tag = (
            soup.find("meta", attrs={"name": "twitter:image"})
            or soup.find("meta", attrs={"name": "twitter:image:src"})
            or soup.find("meta", property="twitter:image")
        )
        if tag and tag.get("content"):
            clean = _clean_url(tag["content"], base_url)
            if clean:
                return clean
        return None

    def extract_from_selectors(self, soup: BeautifulSoup, base_url: str = "") -> Optional[str]:
        """Priority 4: Retailer-specific selectors override point."""
        return None

    def extract(self, html: str, base_url: str = "") -> Optional[str]:
        """Run standard extraction cascade."""
        if not html:
            return None
        soup = BeautifulSoup(html, "lxml")

        # 1. JSON-LD
        img = self.extract_from_json_ld(soup, base_url)
        if img:
            return img

        # 2. OpenGraph
        img = self.extract_from_opengraph(soup, base_url)
        if img:
            return img

        # 3. Twitter
        img = self.extract_from_twitter(soup, base_url)
        if img:
            return img

        # 4. Specific selectors
        img = self.extract_from_selectors(soup, base_url)
        if img:
            return img

        return None


class AmazonImageExtractor(BaseImageExtractor):
    store_id = "amazon_in"

    def extract_from_selectors(self, soup: BeautifulSoup, base_url: str = "") -> Optional[str]:
        # Check landing image element
        img_el = soup.select_one("#landingImage") or soup.select_one("#imgBlkFront") or soup.select_one("#main-image")
        if img_el:
            # Check dynamic image data attribute which has high-res URLs
            dyn_data = img_el.get("data-a-dynamic-image")
            if dyn_data:
                try:
                    dyn_map = json.loads(dyn_data)
                    # Pick the largest image URL based on dimension keys
                    if isinstance(dyn_map, dict) and dyn_map:
                        best_url = max(dyn_map.keys(), key=lambda k: dyn_map[k][0] * dyn_map[k][1] if isinstance(dyn_map[k], list) and len(dyn_map[k]) >= 2 else 0)
                        clean = _clean_url(best_url, base_url)
                        if clean:
                            return clean
                except Exception:
                    pass

            src = img_el.get("src") or img_el.get("data-old-hires")
            clean = _clean_url(src, base_url)
            if clean:
                return clean

        # Check search result style images
        for candidate in soup.select("img.s-image"):
            clean = _clean_url(candidate.get("src"), base_url)
            if clean:
                return clean

        return None


class FlipkartImageExtractor(BaseImageExtractor):
    store_id = "flipkart"

    def extract_from_selectors(self, soup: BeautifulSoup, base_url: str = "") -> Optional[str]:
        # Product detail page main image container
        selectors = [
            "img._396cs4",
            "img.DByuf4",
            "img._2r_T1I",
            "div._2E67eq img",
            "div._1AtVbE img[src*='rukminim']",
            "img[loading='eager'][src*='rukminim']",
        ]
        for sel in selectors:
            for img_el in soup.select(sel):
                # Try srcset / data-src first for high-res CDN image
                candidates = [
                    img_el.get("src"),
                    img_el.get("data-src"),
                ]
                srcset = img_el.get("srcset")
                if srcset:
                    # Pick highest resolution candidate from srcset
                    parts = [p.strip().split(" ")[0] for p in srcset.split(",") if p.strip()]
                    if parts:
                        candidates.insert(0, parts[-1])

                for cand in candidates:
                    clean = _clean_url(cand, base_url)
                    if clean and "rukminim" in clean:
                        return clean
                    elif clean:
                        return clean

        return None


class SnapdealImageExtractor(BaseImageExtractor):
    store_id = "snapdeal"

    def extract_from_selectors(self, soup: BeautifulSoup, base_url: str = "") -> Optional[str]:
        selectors = [
            "#bx-slider-left-image-panel img",
            "img.product-image",
            "ul#bx-slider-left-image-panel li img",
            "img[lazysrc*='sdlcdn']",
            "img[src*='sdlcdn']",
        ]
        for sel in selectors:
            for img_el in soup.select(sel):
                cand = img_el.get("src") or img_el.get("lazysrc") or img_el.get("data-src")
                clean = _clean_url(cand, base_url)
                if clean:
                    return clean
        return None


class CromaImageExtractor(BaseImageExtractor):
    store_id = "croma"

    def extract_from_selectors(self, soup: BeautifulSoup, base_url: str = "") -> Optional[str]:
        selectors = [
            ".main-img img",
            ".cp-product-details img",
            "picture img[src*='croma']",
            "img[src*='media.croma.com']",
        ]
        for sel in selectors:
            for img_el in soup.select(sel):
                cand = img_el.get("src") or img_el.get("data-src")
                clean = _clean_url(cand, base_url)
                if clean:
                    return clean
        return None


class TataCliqImageExtractor(BaseImageExtractor):
    store_id = "tatacliq"

    def extract_from_selectors(self, soup: BeautifulSoup, base_url: str = "") -> Optional[str]:
        selectors = [
            ".ImageGallery__mainImage img",
            ".ProductImage__image",
            "img[src*='tatacliq']",
            "img[src*='tatadigital']",
        ]
        for sel in selectors:
            for img_el in soup.select(sel):
                cand = img_el.get("src") or img_el.get("data-src")
                clean = _clean_url(cand, base_url)
                if clean:
                    return clean
        return None


class RelianceDigitalImageExtractor(BaseImageExtractor):
    store_id = "reliance_digital"

    def extract_from_selectors(self, soup: BeautifulSoup, base_url: str = "") -> Optional[str]:
        selectors = [
            ".pdp__main-image img",
            "img.pdp-image",
            "img[src*='reliancedigital']",
        ]
        for sel in selectors:
            for img_el in soup.select(sel):
                cand = img_el.get("src") or img_el.get("data-src")
                clean = _clean_url(cand, base_url)
                if clean:
                    return clean
        return None


class DesiDimeImageExtractor(BaseImageExtractor):
    store_id = "desidime_feed"

    def extract_from_selectors(self, soup: BeautifulSoup, base_url: str = "") -> Optional[str]:
        # In DesiDime deal details, check the deal image or merchant original image
        selectors = [
            ".deal-image img",
            "img.deal-img",
            "img[src*='cdn0.desidime.com']",
            "img[data-src*='cdn0.desidime.com']",
        ]
        for sel in selectors:
            for img_el in soup.select(sel):
                cand = img_el.get("src") or img_el.get("data-src")
                clean = _clean_url(cand, base_url)
                if clean:
                    return clean
        return None


EXTRACTOR_REGISTRY: Dict[str, BaseImageExtractor] = {
    "amazon_in": AmazonImageExtractor(),
    "flipkart": FlipkartImageExtractor(),
    "snapdeal": SnapdealImageExtractor(),
    "croma": CromaImageExtractor(),
    "tatacliq": TataCliqImageExtractor(),
    "reliance_digital": RelianceDigitalImageExtractor(),
    "desidime_feed": DesiDimeImageExtractor(),
}
_GENERIC_EXTRACTOR = BaseImageExtractor()


def get_extractor_for_store(store_id: Optional[str] = None, url: Optional[str] = None) -> BaseImageExtractor:
    """Resolve the best extractor based on store_id or url domain."""
    if store_id and store_id in EXTRACTOR_REGISTRY:
        return EXTRACTOR_REGISTRY[store_id]

    if url:
        url_lower = url.lower()
        if "amazon" in url_lower:
            return EXTRACTOR_REGISTRY["amazon_in"]
        elif "flipkart" in url_lower:
            return EXTRACTOR_REGISTRY["flipkart"]
        elif "snapdeal" in url_lower:
            return EXTRACTOR_REGISTRY["snapdeal"]
        elif "croma" in url_lower:
            return EXTRACTOR_REGISTRY["croma"]
        elif "tatacliq" in url_lower:
            return EXTRACTOR_REGISTRY["tatacliq"]
        elif "reliancedigital" in url_lower:
            return EXTRACTOR_REGISTRY["reliance_digital"]
        elif "desidime" in url_lower:
            return EXTRACTOR_REGISTRY["desidime_feed"]

    return _GENERIC_EXTRACTOR


def extract_product_image_from_html(
    html: str,
    store_id: Optional[str] = None,
    product_url: Optional[str] = None,
) -> Optional[str]:
    """Extract product image from an HTML string using the modular cascade."""
    if not html:
        return None
    extractor = get_extractor_for_store(store_id, product_url)
    return extractor.extract(html, base_url=product_url or "")


async def fetch_and_extract_product_image(
    product_url: str,
    store_id: Optional[str] = None,
) -> Optional[str]:
    """Fetch a product page and extract the real product image."""
    if not product_url or not product_url.startswith("http"):
        return None

    from ..adapters.scrapers.ssrf import validate_url_for_ssrf
    is_safe, ssrf_reason = validate_url_for_ssrf(product_url)
    if not is_safe:
        logger.warning("[SSRF] Rejected product image fetch for %s: %s", product_url, ssrf_reason)
        return None

    from ..adapters.scrapers.base_scraper import fetch_html
    try:
        html, status = await fetch_html(
            product_url,
            cache_prefix=f"img_pdp_{store_id or 'ext'}",
        )
        if not html or status != 200:
            logger.warning("[IMAGE] Fetch failed for %s (status %s)", product_url, status)
            return None

        img_url = extract_product_image_from_html(html, store_id=store_id, product_url=product_url)
        if img_url and validate_image_url(img_url, store_id=store_id):
            logger.info("[IMAGE] Successfully extracted image for %s: %s", product_url, img_url)
            return img_url

        logger.info("[IMAGE] No valid image found for %s", product_url)
        return None
    except Exception as exc:
        logger.warning("[IMAGE] Error extracting image for %s: %s", product_url, exc)
        return None


async def backfill_deals_images(batch_size: int = 50) -> Dict[str, Any]:
    """Admin background task: safely find deals without images, fetch PDP, and update DB."""
    missing_deals = db.get_deals_missing_images(limit=batch_size)
    total_found = len(missing_deals)

    if total_found == 0:
        return {
            "status": "completed",
            "total_missing": 0,
            "backfilled": 0,
            "failed": 0,
            "message": "All deals already have product images.",
        }

    backfilled = 0
    failed = 0

    for deal in missing_deals:
        deal_id = deal["id"]
        product_url = deal["url"]
        store_id = deal["store_id"]
        title = deal["product_title"]

        try:
            img_url = await fetch_and_extract_product_image(product_url, store_id=store_id)
            if img_url:
                db.update_deal_image(deal_id, img_url)
                backfilled += 1
            else:
                logger.warning("[IMAGE] Missing image for %s (id=%s)", title, deal_id)
                failed += 1
        except Exception as exc:
            logger.error("[IMAGE] Backfill error for deal %s: %s", deal_id, exc)
            failed += 1

    return {
        "status": "completed",
        "total_missing": total_found,
        "backfilled": backfilled,
        "failed": failed,
        "message": f"Backfilled {backfilled} deal images, {failed} remaining without valid image.",
    }
