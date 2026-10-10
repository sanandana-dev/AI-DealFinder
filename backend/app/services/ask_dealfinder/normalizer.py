"""
Product Normalization Layer for Ask DealFinder.
Translates search items into canonical, structured product representations
with clean human-readable titles and structured specifications.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime, timezone

from ...models import UnifiedProductItem, VariantResult
from .classifier import classify_product_type
from .models import NormalizedProduct

KNOWN_BRANDS = [
    "Apple", "Lenovo", "HP", "Dell", "Asus", "Acer", "MSI", "Samsung",
    "Sony", "Xiaomi", "Redmi", "Realme", "OnePlus", "Motorola", "Google",
    "LG", "Boat", "Noise", "JBL", "Zebronics", "Boult", "Fire-Boltt",
    "Infinix", "Honor", "Toshiba", "Canon", "Nikon", "Microsoft"
]


def clean_product_title_and_specs(
    raw_title: str,
    existing_specs: Optional[Dict[str, Any]] = None,
    existing_brand: Optional[str] = None,
) -> Tuple[str, Optional[str], Dict[str, Any]]:
    """
    Cleans raw retailer-scraped titles (e.g. Flipkart card dumps with 'Add To Compare')
    and extracts structured specifications (Processor, RAM, Storage, Display, Graphics).
    """
    if not raw_title or not raw_title.strip():
        return "Verified Product", existing_brand, existing_specs or {}

    raw = raw_title.strip()
    specs: Dict[str, Any] = dict(existing_specs or {})
    detected_brand = existing_brand

    # 1. Detect Brand from raw text if not provided
    if not detected_brand:
        for b in KNOWN_BRANDS:
            if re.search(rf"\b{re.escape(b)}\b", raw, re.IGNORECASE):
                detected_brand = b
                break

    # 2. Extract Specifications from raw title if missing in structured specs
    # CPU / Processor
    if "processor" not in specs and "cpu" not in specs:
        cpu_match = re.search(
            r"\b(Intel\s+Core\s+i[3579]\s+[\w\d]+|AMD\s+Ryzen\s+[3579]\s+[\w\d]+|Apple\s+M[1234](?:\s+Pro|\s+Max)?|Core\s+i[3579](?:\s+Processor)?(?:\s+\d+th\s+Gen)?)\b",
            raw,
            re.IGNORECASE,
        )
        if cpu_match:
            specs["Processor"] = cpu_match.group(1).strip()

    # RAM
    if "ram" in specs or "RAM" in specs or "ram_gb" in specs or "memory" in specs:
        ram_val = specs.get("RAM") or specs.get("ram") or specs.get("ram_gb") or specs.get("memory")
        if ram_val:
            specs["RAM"] = str(ram_val).replace(" ", "")
    else:
        ram_match = re.search(r"\b(\d+\s*GB)\s*(?:DDR\d+)?\s*RAM\b", raw, re.IGNORECASE)
        if not ram_match:
            ram_match = re.search(r"\b(\d+\s*GB)\s+RAM\b", raw, re.IGNORECASE)
        if not ram_match:
            from ...normalize import normalize_ram
            ram_clean = normalize_ram(raw)
            if ram_clean:
                specs["RAM"] = ram_clean
        else:
            specs["RAM"] = ram_match.group(1).replace(" ", "")

    # Storage
    if "storage" in specs or "Storage" in specs or "storage_gb" in specs or "storage_capacity" in specs:
        storage_val = specs.get("Storage") or specs.get("storage") or specs.get("storage_gb") or specs.get("storage_capacity")
        if storage_val:
            specs["Storage"] = str(storage_val).strip()
    else:
        storage_match = re.search(r"\b(\d+\s*(?:GB|TB))\s*(?:SSD|HDD|ROM|NVMe|Storage)\b", raw, re.IGNORECASE)
        if not storage_match:
            from ...normalize import normalize_storage
            storage_clean = normalize_storage(raw)
            if storage_clean:
                specs["Storage"] = storage_clean
        else:
            specs["Storage"] = storage_match.group(0).strip()

    # Screen / Display
    if "screen_size" not in specs and "Display" not in specs:
        display_match = re.search(r"\b(\d{1,2}(?:\.\d+)?)\s*(?:inch|\"|cm\s*Display)\b", raw, re.IGNORECASE)
        if display_match:
            specs["Display"] = f'{display_match.group(1)}"'

    # Graphics / GPU
    if "gpu" not in specs and "Graphics" not in specs:
        gpu_match = re.search(r"\b(RTX\s*\d{4}|GTX\s*\d{4}|Radeon\s*RX\s*\d{4}|Intel\s*Iris\s*X[eE]|Dedicated\s*GPU|Dedicated\s*Graphics)\b", raw, re.IGNORECASE)
        if gpu_match:
            specs["Graphics"] = gpu_match.group(1).strip()

    # 3. Clean Title String
    t = raw

    # Strip 'Add To Compare' or 'Add to Compare' prefix (including when joined without space: 'Add To Comparelenovo')
    t = re.sub(r"^(?:Add\s*To\s*Compare|Add\s*to\s*compare)\s*", "", t, flags=re.IGNORECASE)

    # Cut off at ratings, review counts, prices, bank offers, or spec dumps
    cut_patterns = [
        r"\.\.\.",
        r"\b\d+\.\d+\s*\d*\s*Ratings",
        r"\bRatings\s*&",
        r"\bReviews\b",
        r"[?₹]\s*\d+[\s\d,]*[?₹]",
        r"\d+%\s*Off",
        r"\bBank\s*Offer\b",
        r"\bonly\s*\d+\s*left\b",
        r"\bFree\s*delivery\b",
        r"\bProcessor\s+\d+th\s+Gen\b",
        r"\bOperating\s+System\b",
        r"\bOnsite\s+Warranty\b",
        r"\bYear\s+Warranty\b",
    ]
    for pattern in cut_patterns:
        match = re.search(pattern, t, flags=re.IGNORECASE)
        if match:
            t = t[:match.start()].strip()

    # Strip trailing spec-dump parentheticals like (8GB, 8GB RAM, 15.6")
    t = re.sub(r"\s*\([^)]*(?:RAM|SSD|HDD|GB|TB|cm|\"|\'|ROM)[^)]*\)$", "", t, flags=re.IGNORECASE).strip()

    # Normalize multiple whitespace
    t = re.sub(r"\s+", " ", t).strip()

    # Ensure brand casing is clean at the start
    if detected_brand:
        if t.lower().startswith(detected_brand.lower()):
            t = detected_brand + " " + t[len(detected_brand):].lstrip()
    else:
        for b in KNOWN_BRANDS:
            if t.lower().startswith(b.lower()):
                detected_brand = b
                t = b + " " + t[len(b):].lstrip()
                break

    # Strip trailing graphics/OS tags if title is still overly verbose
    t = re.sub(r"\b(?:Windows\s*11|Windows\s*10|Home\s*Graphics|Integrated\s*Graphics).*$", "", t, flags=re.IGNORECASE).strip()
    t = t.rstrip("-,. ")

    # Fallback if too short
    if len(t) < 4:
        t = raw_title.strip()

    return t, detected_brand, specs


def normalize_unified_product(item: UnifiedProductItem) -> NormalizedProduct:
    """Normalize a UnifiedProductItem into a NormalizedProduct."""
    raw_specs: Dict[str, Any] = {}
    if item.evidence:
        raw_specs.update(item.evidence)

    clean_name, brand, specs = clean_product_title_and_specs(item.title, raw_specs, item.brand)

    # Extract discount info
    orig_price = item.mrp if (item.mrp and item.mrp > item.price) else None
    disc_pct = item.discount_percent or item.verified_discount_pct or item.displayed_discount_pct
    if (not disc_pct or disc_pct <= 0) and orig_price and orig_price > item.price:
        disc_pct = round(((orig_price - item.price) / orig_price) * 100.0, 1)

    prod_type, is_acc = classify_product_type(
        title=clean_name or item.title,
        brand=brand or item.brand,
        category=None,
        price=float(item.price),
        specs=specs,
    )

    return NormalizedProduct(
        name=clean_name,
        brand=brand or item.brand,
        category=None,
        product_type=prod_type,
        is_accessory=is_acc,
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

    raw_specs: Dict[str, Any] = {}
    if variant.specs:
        if variant.specs.storage:
            raw_specs["Storage"] = variant.specs.storage
        if variant.specs.ram:
            raw_specs["RAM"] = variant.specs.ram
        if variant.specs.gpu:
            raw_specs["Graphics"] = variant.specs.gpu
        if variant.specs.cpu:
            raw_specs["Processor"] = variant.specs.cpu
        if variant.specs.screen_size:
            raw_specs["Display"] = variant.specs.screen_size
        if variant.specs.color:
            raw_specs["Color"] = variant.specs.color

    raw_title = variant.canonical_title or offer.source_title
    clean_name, brand, specs = clean_product_title_and_specs(
        raw_title,
        raw_specs,
        variant.specs.brand if variant.specs else None,
    )

    orig_price = offer.mrp if (offer.mrp and offer.mrp > offer.final_price) else None
    disc_pct = offer.discount_pct or offer.verified_discount_pct
    if (not disc_pct or disc_pct <= 0) and orig_price and orig_price > offer.final_price:
        disc_pct = round(((orig_price - offer.final_price) / orig_price) * 100.0, 1)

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

    if (not clean_name or len(clean_name.split()) <= 1) and offer.source_title:
        alt_clean, _, _ = clean_product_title_and_specs(offer.source_title, raw_specs, brand)
        if alt_clean and len(alt_clean.split()) > len((clean_name or "").split()):
            clean_name = alt_clean

    prod_type, is_acc = classify_product_type(
        title=clean_name or raw_title or offer.source_title,
        brand=brand or (variant.specs.brand if variant.specs else None),
        category=variant.category,
        price=float(offer.final_price),
        specs=specs,
    )
    if (not prod_type or prod_type == "general") and variant.specs and variant.specs.product_type:
        prod_type = variant.specs.product_type

    return NormalizedProduct(
        name=clean_name,
        brand=brand or (variant.specs.brand if variant.specs else None),
        category=variant.category,
        product_type=prod_type,
        is_accessory=is_acc,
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
