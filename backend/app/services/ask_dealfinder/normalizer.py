"""
Product Normalization Layer for Ask DealFinder.
Translates search items into canonical, structured product representations
without fabricating missing attributes.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from datetime import datetime, timezone

from ...models import UnifiedProductItem, VariantResult
from .models import NormalizedProduct


def normalize_unified_product(item: UnifiedProductItem) -> NormalizedProduct:
    """Normalize a UnifiedProductItem into a NormalizedProduct."""
    specs: Dict[str, Any] = {}
    if item.evidence:
        specs.update(item.evidence)

    # Extract discount info
    orig_price = item.mrp if (item.mrp and item.mrp > item.price) else None
    disc_pct = item.discount_percent or item.verified_discount_pct or item.displayed_discount_pct

    return NormalizedProduct(
        name=item.title,
        brand=item.brand,
        category=None,
        price=float(item.price),
        currency=item.currency or "INR",
        original_price=orig_price,
        discount_percent=disc_pct,
        store=item.store,
        url=item.store_url,
        image_url=item.image_url,
        rating=item.rating,
        review_count=item.reviews,
        availability=item.availability,
        specifications=specs,
        source=item.source or item.store,
        scraped_at=item.last_checked or datetime.now(timezone.utc).isoformat(),
        deal_score=item.deal_score,
        variant_key=item.variant_key,
    )


def normalize_variant_result(variant: VariantResult) -> NormalizedProduct:
    """Normalize a VariantResult into a NormalizedProduct."""
    best = variant.best_offer
    offer = best.offer

    specs: Dict[str, Any] = {}
    if variant.specs:
        if variant.specs.storage:
            specs["storage"] = variant.specs.storage
        if variant.specs.ram:
            specs["ram"] = variant.specs.ram
        if variant.specs.gpu:
            specs["gpu"] = variant.specs.gpu
        if variant.specs.cpu:
            specs["cpu"] = variant.specs.cpu
        if variant.specs.screen_size:
            specs["screen_size"] = variant.specs.screen_size
        if variant.specs.color:
            specs["color"] = variant.specs.color

    orig_price = offer.mrp if (offer.mrp and offer.mrp > offer.final_price) else None
    disc_pct = offer.discount_pct or offer.verified_discount_pct

    avail_str = "in_stock"
    if hasattr(offer.availability, "value"):
        avail_str = offer.availability.value
    elif isinstance(offer.availability, str):
        avail_str = offer.availability

    scraped_at_str = (
        offer.checked_at.isoformat()
        if hasattr(offer.checked_at, "isoformat")
        else str(offer.checked_at)
    )

    return NormalizedProduct(
        name=variant.canonical_title,
        brand=variant.specs.brand if variant.specs else None,
        category=variant.category,
        price=float(offer.final_price),
        currency=offer.currency or "INR",
        original_price=orig_price,
        discount_percent=disc_pct,
        store=offer.store_name,
        url=offer.url,
        image_url=variant.image_url or offer.image_url,
        rating=offer.seller_rating,
        review_count=None,
        availability=avail_str,
        specifications=specs,
        source=offer.store_name,
        scraped_at=scraped_at_str,
        deal_score=best.deal_score,
        variant_key=variant.variant_key,
    )


def normalize_search_results(
    unified_products: Optional[List[UnifiedProductItem]] = None,
    variant_results: Optional[List[VariantResult]] = None,
) -> List[NormalizedProduct]:
    """
    Normalizes products from either UnifiedProductItems or VariantResults,
    deduplicating by canonical URL or variant key.
    """
    seen_keys = set()
    normalized: List[NormalizedProduct] = []

    if variant_results:
        for v in variant_results:
            key = v.variant_key or v.best_offer.offer.url
            if key not in seen_keys:
                seen_keys.add(key)
                normalized.append(normalize_variant_result(v))

    if unified_products:
        for p in unified_products:
            key = p.variant_key or p.store_url
            if key not in seen_keys:
                seen_keys.add(key)
                normalized.append(normalize_unified_product(p))

    return normalized
