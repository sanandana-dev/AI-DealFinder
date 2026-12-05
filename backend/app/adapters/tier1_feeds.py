"""
Tier 1 Official APIs & Affiliate Network Feed Interfaces.

Provides a uniform adapter contract so approved official APIs (Amazon PA-API /
Creators API, Flipkart Affiliate API) and affiliate-network product feeds
(Cuelinks, Admitad, vCommission) drop in cleanly without changing downstream
normalization, validation, or DB storage.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ..models import Availability, ExtractionMethod, RawOffer


@dataclass(frozen=True)
class Tier1FeedItem:
    store_id: str
    store_name: str
    sku: str
    title: str
    url: str
    price: float
    mrp: Optional[float] = None
    in_stock: bool = True
    seller_name: Optional[str] = None
    image_url: Optional[str] = None
    gtin_ean: Optional[str] = None
    brand: Optional[str] = None


class Tier1SourceAdapter(ABC):
    store_id: str
    store_name: str

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True only when required official credentials/feed URLs are configured."""

    @abstractmethod
    async def fetch_catalog_items(self, query: str, limit: int = 20) -> List[RawOffer]:
        """Fetch verified items from official API/feed and map to RawOffer."""


def feed_item_to_raw_offer(item: Tier1FeedItem) -> RawOffer:
    return RawOffer(
        store_id=item.store_id,
        store_name=item.store_name,
        source_title=item.title,
        url=item.url,
        raw_price=item.price,
        final_price=item.price,
        mrp=item.mrp if (item.mrp is not None and item.mrp >= item.price) else None,
        currency="INR",
        availability=Availability.IN_STOCK if item.in_stock else Availability.OUT_OF_STOCK,
        seller_name=item.seller_name,
        sku=item.sku,
        gtin_ean=item.gtin_ean,
        brand=item.brand,
        image_url=item.image_url,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
    )


class AmazonPAAPIAdapter(Tier1SourceAdapter):
    store_id = "amazon_in"
    store_name = "Amazon.in"

    def __init__(self, associate_tag: str = "", access_key: str = "", secret_key: str = "") -> None:
        self.associate_tag = associate_tag
        self.access_key = access_key
        self.secret_key = secret_key

    def is_configured(self) -> bool:
        return bool(self.associate_tag and self.access_key and self.secret_key)

    async def fetch_catalog_items(self, query: str, limit: int = 10) -> List[RawOffer]:
        if not self.is_configured():
            return []
        # Official PA-API 5.0 / Creators API SearchItems call goes here once approved credentials are provided
        return []


class FlipkartAffiliateAdapter(Tier1SourceAdapter):
    store_id = "flipkart"
    store_name = "Flipkart"

    def __init__(self, affiliate_id: str = "", affiliate_token: str = "") -> None:
        self.affiliate_id = affiliate_id
        self.affiliate_token = affiliate_token

    def is_configured(self) -> bool:
        return bool(self.affiliate_id and self.affiliate_token)

    async def fetch_catalog_items(self, query: str, limit: int = 10) -> List[RawOffer]:
        if not self.is_configured():
            return []
        return []


class AffiliateNetworkFeedAdapter(Tier1SourceAdapter):
    """Generic JSON/CSV product feed adapter for Cuelinks / Admitad / vCommission."""

    def __init__(self, store_id: str, store_name: str, feed_url: str = "") -> None:
        self.store_id = store_id
        self.store_name = store_name
        self.feed_url = feed_url

    def is_configured(self) -> bool:
        return bool(self.feed_url)

    def parse_feed_payload(self, records: List[Dict[str, Any]], limit: int = 20) -> List[RawOffer]:
        offers: List[RawOffer] = []
        for rec in records[:limit]:
            price = float(rec.get("price") or 0)
            url = str(rec.get("url") or "").strip()
            title = str(rec.get("title") or "").strip()
            sku = str(rec.get("sku") or rec.get("id") or "").strip()
            if price <= 0 or not url or not title or not sku:
                continue
            mrp_val = float(rec["mrp"]) if rec.get("mrp") else None
            offers.append(
                feed_item_to_raw_offer(
                    Tier1FeedItem(
                        store_id=self.store_id,
                        store_name=self.store_name,
                        sku=sku,
                        title=title,
                        url=url,
                        price=price,
                        mrp=mrp_val,
                        in_stock=bool(rec.get("in_stock", True)),
                        seller_name=rec.get("seller_name"),
                        image_url=rec.get("image_url"),
                        gtin_ean=rec.get("gtin_ean"),
                        brand=rec.get("brand"),
                    )
                )
            )
        return offers

    async def fetch_catalog_items(self, query: str, limit: int = 20) -> List[RawOffer]:
        if not self.is_configured():
            return []
        return []
