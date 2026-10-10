"""
Engine 4 - ULTRA Alternative Finder.

Deterministically surfaces alternative variants for the same category within a
reasonable price band, ranked by price proximity and deal quality. Uses only
the persisted catalog - never fabricated suggestions.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .. import store
from ... import requirements as reqmod


def find_alternatives(
    product_row: Optional[Dict[str, Any]],
    offer_row: Optional[Dict[str, Any]],
    requirements: Optional[Dict[str, Any]] = None,
    band_fraction: float = 0.35,
    limit: int = 4,
) -> Dict[str, Any]:
    """Return deterministic alternative recommendations for a variant."""
    if not product_row:
        return {
            "alternatives": [], "explanation": "No source product to compare.",
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    product_id = product_row["product_id"]
    category = product_row.get("category") or product_row.get("primary_category")
    brand = product_row.get("brand")
    price = (offer_row or {}).get("current_price")
    if price is None:
        best = store.best_offer_for_product(product_id)
        price = best.get("current_price") if best else None

    candidates: List[Dict[str, Any]] = []
    seen: set[str] = set()

    for product in store.list_catalog_products(limit=500):
        if product["product_id"] == product_id:
            continue
        prod_offer = store.best_offer_for_product(product["product_id"])
        prod_price = prod_offer.get("current_price") if prod_offer else None
        if prod_price is None:
            continue
        if category and product.get("category") not in (None, category):
            continue
        if price is not None and price > 0:
            if prod_price < price * (1 - band_fraction) or prod_price > price * (1 + band_fraction):
                continue
        seen.add(product["product_id"])
        candidates.append((product, prod_offer, prod_price))

    scored: List[Dict[str, Any]] = []
    for product, prod_offer, prod_price in candidates:
        price_diff = abs(prod_price - (price or prod_price))
        deal_score = product.get("deal_score") or 50.0
        spec_map = {
            k: product.get(k) for k in
            ("storage", "ram", "color", "gpu", "screen_size", "cpu")
            if product.get(k)
        }
        evaluation = reqmod.evaluate_product_requirements(
            reqmod.normalize_requirements(requirements),
            product_specs=spec_map,
            product_text=(product.get("canonical_title") or ""),
            price=prod_price,
        )
        scored.append({
            "product_id": product["product_id"],
            "name": product.get("canonical_title"),
            "brand": product.get("brand"),
            "storage": product.get("storage"),
            "ram": product.get("ram"),
            "gpu": product.get("gpu"),
            "price": prod_price,
            "store": prod_offer.get("store_name") if prod_offer else None,
            "url": prod_offer.get("url") if prod_offer else None,
            "offer_id": prod_offer.get("offer_id") if prod_offer else None,
            "deal_score": deal_score,
            "price_difference": round(prod_price - (price or prod_price), 2),
            "match_status": (
                "REQUIREMENTS_MET" if evaluation.eligible
                else "REQUIREMENTS_VIOLATED"
            ),
        })

    scored.sort(key=lambda a: (a["price_difference"], -float(a["deal_score"] or 0)))

    recommendations = []
    for alt in scored[:limit]:
        rec = {
            "product_id": alt["product_id"],
            "name": alt["name"],
            "brand": alt["brand"],
            "price": alt["price"],
            "store": alt["store"],
            "url": alt["url"],
            "offer_id": alt["offer_id"],
            "specs": {
                "storage": alt["storage"], "ram": alt["ram"], "gpu": alt["gpu"],
            },
            "price_difference": alt["price_difference"],
            "match_status": alt["match_status"],
        }
        recommendations.append(rec)

    return {
        "based_on": {
            "product_id": product_id,
            "price": price,
            "category": category,
            "brand": brand,
        },
        "alternatives": recommendations,
        "total_candidates_scanned": len(scored),
        "explanation": (
            f"Same-category variants within "
            f"±{int(band_fraction * 100)}% of the ₹{price:,.0f} reference price, "
            f"ranked by price proximity and deal quality."
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }