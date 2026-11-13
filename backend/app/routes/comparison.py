"""
Comparison API Routes:
- GET /api/v1/compare?keys=key1,key2[,key3,key4]&persona=<opt>&profile=<opt>
- GET /api/v1/compare/suggest?key=key1&limit=6
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query

from app import db
from app.services.comparison import compare_products
from app.services.comparison.loader import load_product_for_comparison
from app.services.comparison.models import ComparisonResponse

logger = logging.getLogger("dealfinder.routes.comparison")

router = APIRouter(prefix="/api/v1/compare", tags=["comparison"])


@router.get("", response_model=ComparisonResponse)
async def get_comparison(
    keys: str = Query(..., description="Comma-separated product IDs or variant keys (2-4 items)"),
    persona: Optional[str] = Query(None, description="Buyer persona: budget, performance, long_term"),
    profile: Optional[str] = Query(None, description="Category profile override: smartphones, laptops, audio, etc."),
):
    """
    Performs head-to-head comparison between 2 and 4 products.
    Returns composite scoring, dynamic weight renormalization, honest date windows,
    key differentiators, marginal value assessment, and transparency data gaps.
    """
    raw_keys = [k.strip() for k in keys.split(",") if k.strip()]

    # Validate 1: Under-minimum check (< 2 keys)
    if len(raw_keys) < 2:
        raise HTTPException(
            status_code=400,
            detail="Comparison requires at least 2 distinct product keys (e.g. ?keys=key1,key2).",
        )

    # Validate 2: Over-maximum check (> 4 keys)
    if len(raw_keys) > 4:
        raise HTTPException(
            status_code=400,
            detail="Comparison supports a maximum of 4 products.",
        )

    # Validate 3: Duplicate keys check
    if len(set(raw_keys)) != len(raw_keys):
        raise HTTPException(
            status_code=400,
            detail="Duplicate product keys are not allowed in comparison.",
        )

    result = compare_products(raw_keys, persona=persona, profile=profile)

    if not result.success:
        detail_msg = result.error or "Failed to load products for comparison."
        raise HTTPException(
            status_code=404,
            detail=detail_msg,
        )

    return result


@router.get("/suggest")
async def get_comparison_suggestions(
    key: str = Query(..., description="Target product ID or variant key"),
    limit: int = Query(6, ge=1, le=10, description="Max suggestions to return (default 6)"),
):
    """
    Finds peer products in the same category within a ±35% price band
    for seamless 1-click comparison additions.
    """
    target, err = load_product_for_comparison(key)
    if not target:
        raise HTTPException(
            status_code=404,
            detail=err.get("message") if err else f"Target product '{key}' not found.",
        )

    category = target.get("category", "generic")
    best_offer = target.get("best_offer")
    price = 0.0
    if best_offer:
        price = float(getattr(best_offer, "price", 0.0) or (best_offer.get("price") if isinstance(best_offer, dict) else 0.0))

    target_pid = target["product_id"]
    target_vk = target["variant_key"]

    min_p = price * 0.65 if price > 0 else 0
    max_p = price * 1.35 if price > 0 else 99999999

    conn = db.get_conn()
    suggestions: List[Dict[str, Any]] = []
    try:
        cur = conn.cursor()
        # Find products in same category and price band, preferably in-stock
        cur.execute(
            """
            SELECT p.product_id, p.variant_key, p.title, p.brand, p.category,
                   p.image_url, p.deal_score, o.current_price, o.mrp, o.store_name, o.availability
            FROM products p
            JOIN offers o ON p.product_id = o.product_id
            WHERE p.product_id != ? AND p.variant_key != ?
              AND p.category = ?
              AND o.current_price >= ? AND o.current_price <= ?
              AND o.current_price > 0
            ORDER BY (CASE WHEN o.availability = 'in_stock' THEN 1 ELSE 0 END) DESC,
                     p.deal_score DESC, o.current_price ASC
            LIMIT ?
            """,
            (target_pid, target_vk, category, min_p, max_p, limit),
        )
        for r in cur.fetchall():
            row = dict(r)
            suggestions.append({
                "product_id": row["product_id"],
                "variant_key": row["variant_key"],
                "title": row["title"],
                "brand": row["brand"],
                "category": row["category"],
                "image_url": row["image_url"],
                "current_price": row["current_price"],
                "mrp": row["mrp"],
                "deal_score": row["deal_score"],
                "store_name": row["store_name"],
                "availability": row.get("availability", "in_stock"),
            })

        # Fallback if no category matches found in price band: search broader category
        if not suggestions:
            cur.execute(
                """
                SELECT p.product_id, p.variant_key, p.title, p.brand, p.category,
                       p.image_url, p.deal_score, o.current_price, o.mrp, o.store_name, o.availability
                FROM products p
                JOIN offers o ON p.product_id = o.product_id
                WHERE p.product_id != ? AND p.variant_key != ?
                  AND p.category = ?
                  AND o.current_price > 0
                ORDER BY (CASE WHEN o.availability = 'in_stock' THEN 1 ELSE 0 END) DESC,
                         p.deal_score DESC
                LIMIT ?
                """,
                (target_pid, target_vk, category, limit),
            )
            for r in cur.fetchall():
                row = dict(r)
                suggestions.append({
                    "product_id": row["product_id"],
                    "variant_key": row["variant_key"],
                    "title": row["title"],
                    "brand": row["brand"],
                    "category": row["category"],
                    "image_url": row["image_url"],
                    "current_price": row["current_price"],
                    "mrp": row["mrp"],
                    "deal_score": row["deal_score"],
                    "store_name": row["store_name"],
                    "availability": row.get("availability", "in_stock"),
                })
    finally:
        conn.close()

    return {
        "target_key": key,
        "category": category,
        "target_price": price,
        "suggestions": suggestions,
    }
