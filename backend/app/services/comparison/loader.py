"""
Comparison Loader:
Fetches canonical product records, best current offers, store ladders, spec tables,
price history, and store policies strictly from local database indices (SLA: p95 < 300ms).
Never invokes live external scrapers synchronously during comparison requests.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from app import db
from app.services.comparison.models import StoreOfferLadderItem
from app.services.spec_extractor import get_product_specs_dict

logger = logging.getLogger("dealfinder.comparison.loader")


def load_product_for_comparison(key: str) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, str]]]:
    """
    Loads a single product by variant_key or product_id.
    Returns (product_data, error_detail).
    """
    cleaned_key = key.strip()
    if not cleaned_key:
        return None, {"key": key, "reason": "invalid_key", "message": "Key cannot be empty."}

    conn = db.get_conn()
    product_row = None
    try:
        cur = conn.cursor()
        # 1. Try finding by variant_key or product_id in products table
        cur.execute(
            """
            SELECT * FROM products
            WHERE variant_key = ? OR product_id = ?
            LIMIT 1
            """,
            (cleaned_key, cleaned_key),
        )
        r = cur.fetchone()
        if r:
            product_row = dict(r)
        else:
            # Fallback to deals table
            cur.execute(
                """
                SELECT variant_key, product_title as title, brand, category,
                       current_price, mrp, deal_score, image_url, store_id, store_name, url
                FROM deals
                WHERE variant_key = ?
                LIMIT 1
                """,
                (cleaned_key,),
            )
            r_deal = cur.fetchone()
            if r_deal:
                product_row = dict(r_deal)
                product_row["product_id"] = product_row["variant_key"]
    finally:
        conn.close()

    if not product_row:
        return None, {
            "key": cleaned_key,
            "reason": "not_found",
            "message": f"Product with key '{cleaned_key}' not found in catalog.",
        }

    product_id = str(product_row.get("product_id") or product_row.get("variant_key"))
    variant_key = str(product_row.get("variant_key") or product_id)

    # 2. Load all offers for this product
    conn = db.get_conn()
    offers: List[StoreOfferLadderItem] = []
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT offer_id, product_id, store_id, store_name, url,
                   current_price, mrp, availability, seller_name, seller_rating,
                   product_rating, product_rating_count
            FROM offers
            WHERE product_id = ?
            ORDER BY current_price ASC
            """,
            (product_id,),
        )
        for o in cur.fetchall():
            row = dict(o)
            price = float(row.get("current_price") or 0.0)
            if price > 0:
                offers.append(
                    StoreOfferLadderItem(
                        store_id=row["store_id"],
                        store_name=row["store_name"] or row["store_id"].title(),
                        price=price,
                        mrp=float(row["mrp"]) if row.get("mrp") else None,
                        url=row.get("url") or "#",
                        availability=str(row.get("availability") or "in_stock").lower(),
                        seller_name=row.get("seller_name"),
                        seller_rating=float(row["seller_rating"]) if row.get("seller_rating") is not None else None,
                        product_rating=float(row["product_rating"]) if row.get("product_rating") is not None else None,
                        product_rating_count=int(row["product_rating_count"]) if row.get("product_rating_count") is not None else None,
                    )
                )
    finally:
        conn.close()

    # Determine best offer: prefer in-stock, then lowest price
    best_offer = None
    if offers:
        in_stock_offers = [o for o in offers if o.availability == "in_stock"]
        if in_stock_offers:
            best_offer = min(in_stock_offers, key=lambda o: o.price)
        else:
            best_offer = min(offers, key=lambda o: o.price)
    else:
        # Construct fallback offer from product row if current_price exists
        if product_row.get("current_price"):
            price = float(product_row["current_price"])
            best_offer = StoreOfferLadderItem(
                store_id=product_row.get("store_id") or "store",
                store_name=product_row.get("store_name") or "Retailer",
                price=price,
                mrp=float(product_row["mrp"]) if product_row.get("mrp") else None,
                url=product_row.get("url") or "#",
                availability="in_stock",
                seller_name=None,
                seller_rating=None,
                product_rating=None,
                product_rating_count=None,
            )
            offers = [best_offer]

    # 3. Load specs
    specs = get_product_specs_dict(product_id, fallback_product=product_row)

    # 4. Load price history daily series
    daily_series_rows = db.get_daily_series(variant_key, days=180)
    daily_series = [dict(r) for r in daily_series_rows]

    # 5. Load offer policy
    policies_map = db.get_offer_policies_for_variants([variant_key])
    policy_list = policies_map.get(variant_key, [])
    policy = policy_list[0] if policy_list else None

    item_data = {
        "product_id": product_id,
        "variant_key": variant_key,
        "title": product_row.get("title") or product_row.get("canonical_title") or "Unnamed Product",
        "brand": product_row.get("brand"),
        "category": product_row.get("category") or "generic",
        "image_url": product_row.get("image_url"),
        "in_stock": (best_offer.availability == "in_stock") if best_offer else False,
        "best_offer": best_offer,
        "all_offers": offers,
        "specs": specs,
        "price_history_series": daily_series,
        "policy": policy,
        "deal_score": product_row.get("deal_score"),
        "recommendation": product_row.get("recommendation"),
        "confidence_score": product_row.get("confidence_score"),
    }
    return item_data, None


def load_comparison_bundle(keys: List[str]) -> Dict[str, Any]:
    """
    Loads between 2 and 4 products for comparison.
    Validates keys, flags unknown keys with machine-readable reasons.
    """
    cleaned_keys = []
    seen = set()
    for k in keys:
        ck = k.strip()
        if ck and ck not in seen:
            seen.add(ck)
            cleaned_keys.append(ck)

    items: List[Dict[str, Any]] = []
    per_key_errors: List[Dict[str, str]] = []

    for k in cleaned_keys:
        item, err = load_product_for_comparison(k)
        if item:
            items.append(item)
        else:
            if err:
                per_key_errors.append(err)

    # Category alignment check
    categories = {it["category"].lower() for it in items if it.get("category")}
    cross_category_warning = None
    primary_category = items[0]["category"] if items else "generic"

    if len(categories) > 1:
        cross_category_warning = (
            f"Comparing across different categories ({', '.join(categories)}). "
            f"Specification comparisons will use generic cross-category weighting."
        )
        primary_category = "generic"

    return {
        "items": items,
        "per_key_errors": per_key_errors,
        "cross_category_warning": cross_category_warning,
        "primary_category": primary_category,
    }
