"""
routes/deals_ajax.py
FastAPI router providing zero-refresh AJAX endpoints for DealFinder:
- GET  /api/v1/deals/search (Instant AJAX Search & Filter Endpoint with 15m Freshness & Card Calc)
- GET  /api/v1/deals/live-status (Lightweight Polling Endpoint for Live Price Patching)
- POST /api/v1/deals/{product_id}/refresh (On-Demand Single Card Refresh)
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Response
from pydantic import BaseModel, Field

from .. import db
from ..services.dataset_search import dataset_search_service
from ..services.live_deals_service import (
    background_verify_deals,
    calculate_card_offer,
    compute_deal_verdict,
    extract_variant_attributes,
    get_live_status_for_products,
    mark_product_for_refresh,
)

logger = logging.getLogger("dealfinder.routes.deals_ajax")

router = APIRouter(tags=["Deals AJAX"])


# ---------------------------------------------------------------------------
# Pydantic v2 Models for API Contracts
# ---------------------------------------------------------------------------

class DealOfferItem(BaseModel):
    store_id: str
    store_name: str
    price: float
    mrp: Optional[float] = None
    url: Optional[str] = None
    in_stock: bool = True
    verification_status: Optional[str] = None


class DealCardItem(BaseModel):
    product_id: str
    variant_key: str
    title: str
    brand: Optional[str] = None
    category: Optional[str] = None
    image_url: Optional[str] = None
    store: str
    store_name: str
    store_url: Optional[str] = None
    affiliate_url: Optional[str] = None
    current_price: float
    mrp: Optional[float] = None
    discount_pct: Optional[int] = None
    effective_card_price: float
    card_savings: float = 0.0
    card_label: Optional[str] = None
    deal_score: str = "BUY"  # BUY, WAIT, AVOID
    deal_score_num: Optional[float] = None
    availability: str = "in_stock"
    in_stock: bool = True
    storage: Optional[str] = None
    ram: Optional[str] = None
    color: Optional[str] = None
    is_updating: bool = False
    verification_status: str = "fresh"  # fresh, stale_verifying, queued, cached_fallback
    last_checked_at: Optional[str] = None
    all_offers: List[DealOfferItem] = Field(default_factory=list)


class DealsSearchResponse(BaseModel):
    query: str
    page: int = 1
    per_page: int = 24
    total_matches: int = 0
    verification_status: str = "fresh"  # fresh, stale_verifying, queued
    task_id: Optional[str] = None
    product_ids: List[str] = Field(default_factory=list)
    products: List[DealCardItem] = Field(default_factory=list)
    selected_card: Optional[str] = None
    selected_stores: List[str] = Field(default_factory=list)


class LiveStatusProductDetail(BaseModel):
    status: str = "verified"  # verified, verifying, cached_fallback
    current_price: float
    effective_card_price: float
    card_savings: float = 0.0
    card_label: Optional[str] = None
    mrp: Optional[float] = None
    deal_score: str = "BUY"  # BUY, WAIT, AVOID
    store: str
    updated_at: str = "Just now"
    last_checked_at: Optional[str] = None


class LiveStatusResponse(BaseModel):
    results: Dict[str, LiveStatusProductDetail]
    all_complete: bool = True


class DealRefreshResponse(BaseModel):
    status: str
    product_id: str
    message: str


# ---------------------------------------------------------------------------
# API Endpoints
# ---------------------------------------------------------------------------

@router.get(
    "/api/v1/deals/search",
    response_model=DealsSearchResponse,
    summary="Instant AJAX Product Search with Bank Card Calculation",
)
@router.get(
    "/api/deals/search",
    response_model=DealsSearchResponse,
    include_in_schema=False,
)
async def search_deals_ajax(
    background_tasks: BackgroundTasks,
    response: Response,
    q: str = Query(..., min_length=1, description="Product search query"),
    stores: Optional[str] = Query(None, description="Comma-separated store filter (e.g. amazon,flipkart,croma)"),
    card: Optional[str] = Query(None, description="Selected bank/credit card (e.g. HDFC, ICICI, SBI, Axis)"),
    sort: str = Query("deal_score", description="Sort order: deal_score, price_asc, discount_desc"),
    page: int = Query(1, ge=1, description="Page number"),
    per_page: int = Query(24, ge=1, le=100, description="Items per page"),
):
    """
    Stage 1 Instant AJAX Search (<100ms response).
    Queries local dataset/catalog first, computes net effective price after bank card offers,
    and returns immediately with no-store cache control while queueing background verification
    for any stale listings (>15 minutes old).
    """
    # Force client to always receive fresh JSON without caching
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"

    clean_q = q.strip()
    selected_stores_list = [s.strip().lower() for s in stores.split(",") if s.strip()] if stores else []

    # 1. High-speed local database catalog query (<15ms)
    ds_res = dataset_search_service.search(
        query=clean_q,
        limit=max(60, per_page * page + 20),
    )
    raw_products = ds_res.get("products", [])

    cards: List[DealCardItem] = []
    items_to_verify: List[Dict[str, Any]] = []
    updating_ids: List[str] = []

    now = datetime.now(timezone.utc)
    freshness_threshold_seconds = 15 * 60  # 15 minutes

    for p in raw_products:
        p_dict = p.__dict__ if hasattr(p, "__dict__") else dict(p)

        p_id = str(p_dict.get("product_id") or p_dict.get("variant_key") or uuid.uuid4())
        v_key = str(p_dict.get("variant_key") or p_id)
        p_title = str(p_dict.get("title") or "Product")
        p_store = str(p_dict.get("store") or "Amazon India")

        # Filter by requested stores if any specified
        if selected_stores_list:
            store_match = any(st in p_store.lower() for st in selected_stores_list)
            if not store_match:
                continue

        p_price = float(p_dict.get("price") or p_dict.get("best_price") or 0.0)
        p_mrp = float(p_dict.get("mrp") or 0.0) if p_dict.get("mrp") else None
        if p_mrp and p_mrp < p_price:
            p_mrp = p_price

        p_score = p_dict.get("deal_score")
        deal_verdict = compute_deal_verdict(p_score, p_price, p_mrp)

        # 2. Compute Bank Card Offer & Net Effective Price
        eff_price, savings, card_label = calculate_card_offer(p_price, p_store, card)

        # 3. Calculate Discount Percentage
        disp_pct = None
        if p_mrp and p_mrp > p_price:
            disp_pct = round(((p_mrp - p_price) / p_mrp) * 100)

        # 4. Extract Variant Attributes (Keeping 128GB, 256GB, 512GB strictly separated)
        variant_attrs = extract_variant_attributes(p_title)

        # 5. Check Freshness (15-Minute Threshold)
        last_chk = p_dict.get("last_checked")
        is_stale = True
        last_chk_iso = None

        if last_chk:
            try:
                if isinstance(last_chk, str):
                    chk_dt = datetime.fromisoformat(last_chk.replace("Z", "+00:00"))
                else:
                    chk_dt = last_chk
                age_s = (now - chk_dt).total_seconds()
                if age_s < freshness_threshold_seconds:
                    is_stale = False
                last_chk_iso = chk_dt.isoformat()
            except Exception:
                is_stale = True

        if is_stale:
            item_status = "stale_verifying"
            is_updating = True
            updating_ids.append(p_id)
            items_to_verify.append({
                "product_id": p_id,
                "store": p_store,
                "current_price": p_price,
                "mrp": p_mrp,
                "title": p_title,
                "url": p_dict.get("store_url"),
                "deal_score": deal_verdict,
                "deal_score_num": p_score,
            })
            # Initialize in ledger
            await mark_product_for_refresh(p_id, p_store, p_price, p_mrp)
        else:
            item_status = "fresh"
            is_updating = False

        # Format offers list
        all_offers_list: List[DealOfferItem] = []
        for off in p_dict.get("all_store_offers", []):
            o_dict = off.__dict__ if hasattr(off, "__dict__") else dict(off)
            all_offers_list.append(DealOfferItem(
                store_id=str(o_dict.get("store_id") or o_dict.get("store") or "store"),
                store_name=str(o_dict.get("retailer_name") or o_dict.get("store") or "Store"),
                price=float(o_dict.get("price") or p_price),
                mrp=float(o_dict.get("mrp") or p_mrp) if o_dict.get("mrp") or p_mrp else None,
                url=o_dict.get("store_url"),
                in_stock=bool(o_dict.get("in_stock", True)),
                verification_status=o_dict.get("verification_status"),
            ))

        card_item = DealCardItem(
            product_id=p_id,
            variant_key=v_key,
            title=p_title,
            brand=p_dict.get("brand"),
            category=p_dict.get("category"),
            image_url=p_dict.get("image_url"),
            store=p_store,
            store_name=p_store,
            store_url=p_dict.get("store_url"),
            affiliate_url=p_dict.get("affiliate_url"),
            current_price=p_price,
            mrp=p_mrp,
            discount_pct=disp_pct,
            effective_card_price=eff_price,
            card_savings=savings,
            card_label=card_label,
            deal_score=deal_verdict,
            deal_score_num=p_score,
            availability=p_dict.get("availability") or "in_stock",
            in_stock=bool(p_dict.get("in_stock", True)),
            storage=variant_attrs["storage"],
            ram=variant_attrs["ram"],
            color=variant_attrs["color"],
            is_updating=is_updating,
            verification_status=item_status,
            last_checked_at=last_chk_iso or now.isoformat(),
            all_offers=all_offers_list,
        )
        cards.append(card_item)

    # 6. Sorting
    if sort == "price_asc":
        cards.sort(key=lambda c: c.effective_card_price)
    elif sort == "discount_desc":
        cards.sort(key=lambda c: c.discount_pct or 0, reverse=True)
    else:  # deal_score (BUY > WAIT > AVOID, then numerical score)
        def score_sort_key(c: DealCardItem):
            v_rank = 3 if c.deal_score == "BUY" else (2 if c.deal_score == "WAIT" else 1)
            return (v_rank, c.deal_score_num or 0.0)
        cards.sort(key=score_sort_key, reverse=True)

    # 7. Pagination
    total_matches = len(cards)
    start_idx = (page - 1) * per_page
    end_idx = start_idx + per_page
    paginated_cards = cards[start_idx:end_idx]

    # 8. Queue Background Scraper Refreshes for Stale Items
    overall_status = "fresh"
    task_id = None
    if items_to_verify:
        overall_status = "stale_verifying"
        task_id = str(uuid.uuid4())
        background_tasks.add_task(background_verify_deals, items_to_verify[:5])

    return DealsSearchResponse(
        query=clean_q,
        page=page,
        per_page=per_page,
        total_matches=total_matches,
        verification_status=overall_status,
        task_id=task_id,
        product_ids=updating_ids,
        products=paginated_cards,
        selected_card=card,
        selected_stores=selected_stores_list,
    )


@router.get(
    "/api/v1/deals/live-status",
    response_model=LiveStatusResponse,
    summary="Lightweight AJAX Polling Endpoint for Live Deal Updates",
)
@router.get(
    "/api/deals/live-status",
    response_model=LiveStatusResponse,
    include_in_schema=False,
)
async def get_live_status(
    response: Response,
    product_ids: str = Query(..., description="Comma-separated product IDs showing verifying state"),
    card: Optional[str] = Query(None, description="Active bank card for recalculated effective price"),
):
    """
    Stage 2 Polling Endpoint.
    Checks the in-memory task ledger and database for live updates on the requested IDs.
    Returns status: verified, verifying, or cached_fallback (429/timeout resilience).
    """
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"

    id_list = [pid.strip() for pid in product_ids.split(",") if pid.strip()]
    if not id_list:
        return LiveStatusResponse(results={}, all_complete=True)

    results_dict, all_complete = await get_live_status_for_products(id_list, card=card)

    pydantic_results: Dict[str, LiveStatusProductDetail] = {}
    for pid, res in results_dict.items():
        pydantic_results[pid] = LiveStatusProductDetail(
            status=res.get("status", "verified"),
            current_price=float(res.get("current_price") or 0.0),
            effective_card_price=float(res.get("effective_card_price") or 0.0),
            card_savings=float(res.get("card_savings") or 0.0),
            card_label=res.get("card_label"),
            mrp=float(res["mrp"]) if res.get("mrp") else None,
            deal_score=res.get("deal_score", "BUY"),
            store=res.get("store", "Amazon India"),
            updated_at=res.get("updated_at", "Just now"),
            last_checked_at=res.get("last_checked_at"),
        )

    return LiveStatusResponse(
        results=pydantic_results,
        all_complete=all_complete,
    )


@router.post(
    "/api/v1/deals/{product_id}/refresh",
    response_model=DealRefreshResponse,
    summary="On-Demand Single Card Live Price Refresh",
)
@router.post(
    "/api/deals/{product_id}/refresh",
    response_model=DealRefreshResponse,
    include_in_schema=False,
)
async def refresh_single_deal(
    product_id: str,
    background_tasks: BackgroundTasks,
    response: Response,
):
    """
    On-Demand Single Card Refresh.
    Triggered when the user clicks 'Refresh Live Price' on any individual deal card.
    Marks the item in the ledger and launches immediate background re-verification.
    """
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"

    # Lookup existing product details
    row = db.get_product_by_id(product_id)
    p_store = "Amazon India"
    p_price = 0.0
    p_mrp = 0.0
    p_title = product_id

    if row:
        r_dict = dict(row)
        p_price = float(r_dict.get("current_price") or r_dict.get("median_90d") or 0.0)
        p_mrp = float(r_dict.get("current_mrp") or p_price)
        p_title = r_dict.get("canonical_title") or r_dict.get("title") or product_id

    await mark_product_for_refresh(product_id, p_store, p_price, p_mrp)

    background_tasks.add_task(
        background_verify_deals,
        [{
            "product_id": product_id,
            "store": p_store,
            "current_price": p_price,
            "mrp": p_mrp,
            "title": p_title,
        }],
    )

    return DealRefreshResponse(
        status="refreshing",
        product_id=product_id,
        message="Live price verification initiated in background",
    )
