from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import sqlite3
import time
from typing import Any, Dict, List, Optional
import re

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .orchestrator import real_adapters, run_search, run_search_with_fallback, run_search_with_fallback as _orchestrator_search_fallback
from .services.unified_search import unified_search_service
from .models import SchedulerStatus, SearchResponse, SourceHealthDetail, VariantResult
from .pricing import compute_history_stats
from .search.job_manager import search_job_manager

import urllib.parse
from fastapi import Header
from pydantic import BaseModel
from .config import settings

logger = logging.getLogger("dealfinder.api")

app = FastAPI(
    title="DealFinder API",
    description="Search engine focused on finding genuinely-verified best deals across stores.",
    version="0.1.0",
)


@app.on_event("startup")
async def _startup():
    try:
        db.init_db()
    except sqlite3.OperationalError as exc:
        msg = str(exc).lower()
        if "locked" in msg or "busy" in msg:
            logger.error(
                "Database is locked. Stop other DealFinder processes "
                "(Telegram bot, old uvicorn) and retry."
            )
        raise
    if not settings.admin_api_key:
        logger.warning(
            "[SECURITY] settings.admin_api_key is unset. Admin endpoints (/api/v1/admin/*) "
            "are running in open/development mode. Configure ADMIN_API_KEY in production."
        )
    if settings.is_scheduler_enabled:
        if getattr(app.state, "scheduler", None) is None:
            bot_or_none = None
            if settings.telegram_bot_token:
                try:
                    from telegram import Bot
                    bot_or_none = Bot(token=settings.telegram_bot_token)
                except (ImportError, ModuleNotFoundError):
                    bot_or_none = None

            from .services.scheduler import build_scheduler
            import app.services.scheduler as scheduler_module
            scheduler = build_scheduler(bot_or_none)
            scheduler.start()
            app.state.scheduler = scheduler
            scheduler_module._scheduler_instance = scheduler


@app.on_event("shutdown")
async def _shutdown():
    logger.info("[SHUTDOWN] DealFinder shutting down gracefully...")
    scheduler = getattr(app.state, "scheduler", None)
    if scheduler is not None:
        try:
            scheduler.shutdown(wait=False)
        except Exception as e:
            logger.debug("Error shutting down scheduler: %s", e)
        app.state.scheduler = None
        import app.services.scheduler as scheduler_module
        scheduler_module._scheduler_instance = None

import threading
import time
from collections import defaultdict

_rate_limit_lock = threading.Lock()
_search_request_timestamps: dict[str, list[float]] = defaultdict(list)


def check_search_rate_limit(request: Request):
    limit = settings.search_rate_limit_per_minute
    if limit <= 0:
        return
    client_ip = request.client.host if request.client else "unknown"
    now = time.time()
    cutoff = now - 60.0

    with _rate_limit_lock:
        timestamps = [ts for ts in _search_request_timestamps[client_ip] if ts > cutoff]
        if len(timestamps) >= limit:
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded: maximum {limit} searches per minute. Please retry shortly.",
                headers={"Retry-After": "60"},
            )
        timestamps.append(now)
        _search_request_timestamps[client_ip] = timestamps


import hmac


def require_admin(
    x_admin_key: Optional[str] = Header(None, alias="X-Admin-Key"),
):
    if not settings.admin_api_key:
        raise HTTPException(
            status_code=503,
            detail="Admin disabled: ADMIN_API_KEY is not configured",
        )
    if not x_admin_key:
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: Missing X-Admin-Key header",
        )
    if not hmac.compare_digest(x_admin_key, settings.admin_api_key):
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Invalid admin key",
        )
    return True


require_admin_key = require_admin


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from .auth import get_current_user, get_current_user_or_guest, router as auth_router
from .plans import (
    ALL_PLANS,
    DEMO_ACCOUNTS,
    PLAN_FEATURES,
    PLAN_FREE,
    PLAN_PRO,
    PLAN_ULTRA,
    can_access,
    get_feature_locked_detail,
    get_user_plan,
    require_feature,
)
app.include_router(auth_router)
from .ai.api import ai_api_router, admin_ai_router
from .ai.gateway import GatewayServiceUnavailable
app.include_router(ai_api_router)
app.include_router(admin_ai_router)

# ULTRA Buyer Intelligence Engine pipeline (gated endpoints + 403 contract)
from .ultra.gating import register_ultra_handlers
from .ultra.router import router as ultra_router
register_ultra_handlers(app)
app.include_router(ultra_router)


@app.exception_handler(GatewayServiceUnavailable)
async def gateway_service_unavailable_handler(request: Request, exc: GatewayServiceUnavailable):
    logger.warning("[API] GatewayServiceUnavailable caught at application layer: %s", exc)
    return JSONResponse(
        status_code=503,
        content={
            "error": "ai_unavailable",
            "code": "AI_SERVICE_UNAVAILABLE",
            "message": str(exc) or "AI Shopping Assistant is temporarily unavailable. You can still search products normally.",
            "retryable": True,
        },
    )


@app.get("/api/v1/plans")
def get_plans_info(user: dict = Depends(get_current_user_or_guest)):
    plan = get_user_plan(user)
    return {
        "current_plan": plan,
        "email": user.get("email"),
        "plans": ALL_PLANS,
        "features": PLAN_FEATURES,
        "access": PLAN_FEATURES.get(plan, PLAN_FEATURES[PLAN_FREE]),
    }


ALLOWED_DOMAINS = {
    "amazon.in",
    "www.amazon.in",
    "flipkart.com",
    "www.flipkart.com",
    "croma.com",
    "www.croma.com",
    "reliancedigital.in",
    "www.reliancedigital.in",
    "snapdeal.com",
    "www.snapdeal.com",
    "tatacliq.com",
    "www.tatacliq.com",
    "myntra.com",
    "www.myntra.com",
    "ajio.com",
    "www.ajio.com",
    "meesho.com",
    "www.meesho.com",
}


def validate_product_url(url: str) -> str:
    """Validate URL protocol scheme and enforce retailer allowlist against SSRF."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(status_code=400, detail="Invalid protocol scheme")
    hostname = parsed.hostname.lower() if parsed.hostname else ""
    if not any(hostname == d or hostname.endswith("." + d) for d in ALLOWED_DOMAINS):
        raise HTTPException(status_code=400, detail="Domain not supported for verification")
    return url

# Simple in-memory index of the last search's variant results, keyed by
# variant_key, so the detail endpoints (/products/{id}, /offers, /history)
# have something to look up in this single-process demo. A production
# deployment would back this with the `products`/`offers` tables directly.
_last_results_index: Dict[str, VariantResult] = {}




import time
from .search.router import search_router
from .common.taxonomy import get_taxonomy, get_category, TAXONOMY


@app.get("/api/v1/search/stream")
@app.get("/api/search/stream")
async def search_stream(
    request: Request,
    q: str = Query(..., min_length=2, description="Natural language search query"),
    category: Optional[str] = Query(None, description="Optional primary category slug filter"),
    subcategory: Optional[str] = Query(None, description="Optional subcategory slug filter"),
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    brand: Optional[str] = None,
    min_deal_score: Optional[float] = None,
    sort_by: str = Query("deal_score_desc", pattern="^(deal_score_desc|price_asc|freshness_desc)$"),
):
    """
    Streaming SSE endpoint delivering instant local catalog hits (<20ms),
    followed by incremental retailer updates as each adapter finishes.
    """
    generator = search_job_manager.stream_search(
        query=q,
        category=category,
        subcategory=subcategory,
        min_price=min_price,
        max_price=max_price,
        brand=brand,
        min_deal_score=min_deal_score,
        sort_by=sort_by,
        use_cache=True,
        request=request,
    )
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/v1/search/jobs/{job_id}")
async def get_search_job(job_id: str):
    """
    Inspect the progress or result of an asynchronous search job.
    """
    job = search_job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Search job not found or expired")
    return {
        "job_id": job.job_id,
        "query": job.query,
        "status": job.status,
        "total_stores": job.total_stores,
        "completed_stores": job.completed_stores,
        "failed_stores": job.failed_stores,
        "products_count": len(job.products),
        "products": job.products,
        "warnings": job.warnings,
        "error": job.error,
    }


@app.get("/api/v1/search", response_model=SearchResponse)
@app.get("/api/search", response_model=SearchResponse)
async def search(
    request: Request,
    q: str = Query(..., min_length=2, description="Natural language search query"),
    category: Optional[str] = Query(None, description="Optional primary category slug filter"),
    subcategory: Optional[str] = Query(None, description="Optional subcategory slug filter"),
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    brand: Optional[str] = None,
    min_deal_score: Optional[float] = None,
    sort_by: str = Query("deal_score_desc", pattern="^(deal_score_desc|price_asc|freshness_desc)$"),
):
    check_search_rate_limit(request)
    try:
        is_custom_fallback = run_search_with_fallback is not _orchestrator_search_fallback

        if is_custom_fallback:
            response = await run_search_with_fallback(q, use_cache=True)
            results = response.results
            if min_price is not None:
                results = [r for r in results if r.best_offer.offer.final_price >= min_price]
            if max_price is not None:
                results = [r for r in results if r.best_offer.offer.final_price <= max_price]
            if brand:
                results = [r for r in results if (r.specs.brand or "").lower() == brand.lower()]
            if min_deal_score is not None:
                results = [r for r in results if r.best_offer.deal_score is not None and r.best_offer.deal_score >= min_deal_score]

            if sort_by == "price_asc":
                results = sorted(results, key=lambda r: r.best_offer.offer.final_price)
            elif sort_by == "freshness_desc":
                results = sorted(results, key=lambda r: r.best_offer.offer.checked_at, reverse=True)
            else:
                from .value_ranking import is_category_shaped_query, rank_by_value
                if is_category_shaped_query(response.parsed_intent) and response.parsed_intent.category:
                    results = rank_by_value(results, response.parsed_intent.category)
                else:
                    results = sorted(results, key=lambda r: r.best_offer.deal_score if r.best_offer.deal_score is not None else -1.0, reverse=True)

            response.results = results
            response.total_matches = len(results)
        else:
            response = await search_router.route_and_search(
                query=q,
                category=category,
                subcategory=subcategory,
                min_price=min_price,
                max_price=max_price,
                brand=brand,
                min_deal_score=min_deal_score,
                sort_by=sort_by,
                use_cache=True,
            )

        for r in response.results:
            _last_results_index[r.variant_key] = r

        return response
    except asyncio.CancelledError:
        logger.info("[API] Search request cancelled by client or server shutdown (query='%s')", q)
        return Response(status_code=499, content="Client Closed Request")


# ---------------------------------------------------------------------------
# Ask DealFinder — Natural-Language AI Shopping Assistant
# ---------------------------------------------------------------------------
from .services.ask_dealfinder import (
    ask_dealfinder as _ask_service,
    execute_ask_action as _ask_action_service,
    AskDealFinderRequest,
    AskDealFinderResponse,
    AskActionRequest,
    AskActionResponse,
)

# ULTRA enrichment helpers (never break the ask response if they fail)
from .ultra import service as _ultra_service
from .ultra import store as _ultra_store


def _attach_ultra_intelligence(
    response: Any, current_user: dict
) -> Any:
    """Server-side enrichment of Ask DealFinder responses for ULTRA buyers.

    Adds verified spec/cost/policy intelligence for the top recommendation
    and the buyer-profile ordering signal. Best-effort: any failure leaves the
    normal response untouched.
    """
    plan = get_user_plan(current_user)
    if plan != PLAN_ULTRA:
        return response
    try:
        products = getattr(response, "products", None) or []
        if not products:
            return response
        top = products[0]
        ref = top.variant_key or top.id
        profile = _ultra_store.get_profile(current_user.get("user_id"))
        intelligence = _ultra_service.build_product_intelligence(
            ref, requirements=None, profile=profile
        )
        if intelligence.get("error"):
            return response
        intelligence["source_product"] = {
            "id": top.id,
            "name": top.name,
            "price": top.price,
            "store": top.store,
        }
        try:
            response.ultra_intelligence = intelligence
        except Exception:
            pass
    except Exception:
        pass
    return response


@app.post("/api/v1/ask", response_model=AskDealFinderResponse)
@app.post("/api/ask", response_model=AskDealFinderResponse)
@app.post("/api/v1/ask-dealfinder", response_model=AskDealFinderResponse)
@app.post("/api/ask-dealfinder", response_model=AskDealFinderResponse)
async def ask_endpoint(
    req: AskDealFinderRequest,
    current_user: dict = Depends(require_feature("ai_assistant")),
):
    """
    Ask DealFinder: Submit conversational shopping requirements.
    Searches live stores via existing scrapers, normalizes and filters items,
    and returns verified deals accompanied by AI trade-off analysis.
    """
    query = req.get_query()
    if len(query) < 2:
        raise HTTPException(status_code=400, detail="Query must be at least 2 characters long")
    profile = None
    if get_user_plan(current_user) == PLAN_ULTRA:
        profile = _ultra_store.get_profile(current_user.get("user_id"))
    response = await _ask_service(
        query=query, session_id=req.get_session_id(), buyer_profile=profile
    )
    return _attach_ultra_intelligence(response, current_user)


@app.post("/api/v1/ask/action", response_model=AskActionResponse)
@app.post("/api/ask/action", response_model=AskActionResponse)
@app.post("/api/v1/ask-dealfinder/action", response_model=AskActionResponse)
@app.post("/api/ask-dealfinder/action", response_model=AskActionResponse)
async def ask_action_endpoint(
    req: AskActionRequest,
    current_user: dict = Depends(require_feature("ai_assistant")),
):
    """
    Execute structured Ask DealFinder button actions (e.g., FIND_CHEAPER, COMPARE_TOP_2, etc.).
    Preserves active shopping session context and executes grounded decision logic.
    """
    if not req.action:
        raise HTTPException(status_code=400, detail="Action must be specified")
    return await _ask_action_service(req)


@app.get("/api/v1/ask", response_model=AskDealFinderResponse)
@app.get("/api/ask", response_model=AskDealFinderResponse)
@app.get("/api/v1/ask-dealfinder", response_model=AskDealFinderResponse)
@app.get("/api/ask-dealfinder", response_model=AskDealFinderResponse)
async def ask_endpoint_get(
    q: str = Query(..., min_length=2, description="Natural language shopping query"),
    session_id: Optional[str] = Query(None, description="Optional conversation session ID"),
    conversation_id: Optional[str] = Query(None, description="Optional conversation ID alias"),
    current_user: dict = Depends(require_feature("ai_assistant")),
):
    """GET convenience interface for Ask DealFinder."""
    effective_session_id = session_id or conversation_id
    profile = None
    if get_user_plan(current_user) == PLAN_ULTRA:
        profile = _ultra_store.get_profile(current_user.get("user_id"))
    response = await _ask_service(
        query=q.strip(), session_id=effective_session_id, buyer_profile=profile
    )
    return _attach_ultra_intelligence(response, current_user)


@app.get("/api/v1/check", response_model=SearchResponse)
async def check(
    q: str = Query(..., min_length=2, description="Product URL or product name to check"),
):
    search_query = q.strip()
    if search_query.startswith("http://") or search_query.startswith("https://"):
        parsed = urllib.parse.urlparse(search_query)
        hostname = (parsed.hostname or "").lower()
        if not any(hostname == d or hostname.endswith("." + d) for d in ALLOWED_DOMAINS):
            raise HTTPException(status_code=400, detail="We don't support this retailer yet")
        
        # Derive product search terms from URL slug if available
        path_segments = [s for s in parsed.path.split("/") if s and s.lower() not in ("dp", "p", "gp", "product", "item", "buy", "pd")]
        derived = ""
        if path_segments:
            slug = path_segments[0]
            derived = re.sub(r"[-_+]+", " ", slug).strip()
            derived = re.sub(r"\b[A-Z0-9]{10}\b", "", derived).strip()
        if len(derived) >= 3:
            search_query = derived

    try:
        start_time = time.perf_counter()
        response = await run_search_with_fallback(search_query)
        response.search_time_ms = int((time.perf_counter() - start_time) * 1000)

        if response.results:
            top_variant = response.results[0]
            response.top_result = top_variant
            response.results = [top_variant]
            response.total_matches = 1
            from .orchestrator import _build_unified_products
            response.products = _build_unified_products(response.results)
            if response.products:
                response.best_price = response.products[0].best_price
                response.stores_compared = response.products[0].stores_compared
            for r in response.results:
                _last_results_index[r.variant_key] = r
        else:
            response.top_result = None
            response.results = []
            response.total_matches = 0
            response.products = []
            response.best_price = None
            response.stores_compared = 0

        return response
    except asyncio.CancelledError:
        logger.info("[API] Check request cancelled by client or server shutdown (query='%s')", q)
        return Response(status_code=499, content="Client Closed Request")


# ---------------------------------------------------------------------------
# Tracking & Watchlist API (Phase 3.2)
# ---------------------------------------------------------------------------

class UserTrackRequest(BaseModel):
    variant_key: str
    target_price: Optional[float] = None


@app.post("/api/v1/track")
def track_product(req: UserTrackRequest, current_user: dict = Depends(require_feature("watchlist"))):
    res = db.add_tracked_product(
        user_id=current_user["user_id"],
        variant_key=req.variant_key,
        target_price=req.target_price,
    )
    sched = db.get_tracked_product_schedule(req.variant_key)
    return {"status": "tracked", "data": res, "schedule": sched}


@app.delete("/api/v1/track/{variant_key:path}")
def untrack_product(variant_key: str, current_user: dict = Depends(require_feature("watchlist"))):
    removed = db.remove_tracked_product(
        user_id=current_user["user_id"],
        variant_key=variant_key,
    )
    if not removed:
        raise HTTPException(status_code=404, detail="Tracked product not found")
    return {"status": "untracked", "variant_key": variant_key}


@app.get("/api/v1/track/mine")
def get_my_tracked_products(current_user: dict = Depends(require_feature("watchlist"))):
    items = db.get_tracked_products_by_user(user_id=current_user["user_id"])
    return {"tracked": items, "total": len(items)}


@app.post("/api/v1/track/refresh/{variant_key:path}")
async def refresh_tracked_product_now(
    variant_key: str,
    current_user: dict = Depends(require_feature("watchlist")),
):
    from .services.tier_scheduler import refresh_variant_price
    result = await refresh_variant_price(variant_key, force=True)
    return result


@app.get("/api/v1/track/schedule/{variant_key:path}")
def get_variant_schedule_and_sources(
    variant_key: str,
    current_user: dict = Depends(require_feature("watchlist")),
):
    sched = db.get_tracked_product_schedule(variant_key)
    retailers = db.get_tracked_retailer_observations(variant_key)
    return {"schedule": sched, "retailers": retailers}


# ---------------------------------------------------------------------------
# Deal Radar Feed API (Phase 3.3)
# ---------------------------------------------------------------------------

@app.get("/api/v1/deal-radar")
def get_deal_radar(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    events = db.get_recent_deal_events(limit=limit, offset=offset)
    return {"events": events, "total": len(events), "limit": limit, "offset": offset}


# ---------------------------------------------------------------------------
# Product Face-Off & Comparison API (Phase 4.1)
# ---------------------------------------------------------------------------

class CompareRequest(BaseModel):
    variant_keys: List[str] = []
    items: Optional[List[Dict[str, Any]]] = None
    products: Optional[List[Dict[str, Any]]] = None


CompareRequest.model_rebuild()


@app.post("/api/v1/compare")
def compare_products(
    req: CompareRequest,
    current_user: dict = Depends(require_feature("compare")),
):
    # Deduplicate keys while preserving order
    unique_keys = []
    for k in (req.variant_keys or []):
        if k and k not in unique_keys:
            unique_keys.append(k)

    # Build client payload mapping for instant fallback
    client_payload = (req.products or []) + (req.items or [])
    client_map = {}
    for it in client_payload:
        if not isinstance(it, dict):
            continue
        vk = it.get("variant_key") or it.get("product_id") or it.get("title")
        if vk:
            client_map[vk] = it
        if it.get("title"):
            client_map[it["title"].strip().lower()] = it

    # If keys were not provided, extract from client payload
    if len(unique_keys) < 2 and client_payload:
        for it in client_payload:
            vk = it.get("variant_key") or it.get("product_id") or it.get("title")
            if vk and vk not in unique_keys:
                unique_keys.append(vk)

    if len(unique_keys) < 2 or len(unique_keys) > 4:
        raise HTTPException(status_code=400, detail="Comparison requires 2 to 4 variant keys")

    from .comparison import format_faceoff_comparison, _extract_spec_from_title

    compared_items = []
    for v_key in unique_keys:
        # 1. Check in-memory search index first
        in_mem = _last_results_index.get(v_key)

        # 2. Check search_job_manager active/recent jobs
        if not in_mem:
            for job in list(search_job_manager.jobs.values()):
                for vr in getattr(job, "results", []):
                    if getattr(vr, "variant_key", None) == v_key:
                        in_mem = vr
                        _last_results_index[v_key] = vr
                        break
                if in_mem:
                    break

        if in_mem:
            best = in_mem.best_offer
            price = best.offer.final_price
            mrp = best.offer.mrp
            disc = getattr(best.offer, "discount_pct", None) or (round(((mrp - price) / mrp) * 100) if mrp and mrp > price else None)
            ver_disc = getattr(best.offer, "verified_discount_pct", None)
            avail_val = best.offer.availability.value if hasattr(best.offer.availability, "value") else str(best.offer.availability)

            offers_list = []
            for so in in_mem.all_offers:
                o_avail = so.offer.availability.value if hasattr(so.offer.availability, "value") else str(so.offer.availability)
                offers_list.append({
                    "store_name": so.offer.store_name,
                    "store_id": so.offer.store_id,
                    "price": so.offer.final_price,
                    "mrp": so.offer.mrp,
                    "url": so.offer.url,
                    "availability": o_avail,
                    "seller_name": so.offer.seller_name,
                    "product_rating": so.offer.product_rating,
                    "review_count": so.offer.review_count,
                })

            compared_items.append({
                "variant_key": v_key,
                "title": in_mem.canonical_title,
                "price": price,
                "mrp": mrp,
                "displayed_discount_pct": disc,
                "verified_discount_pct": ver_disc,
                "deal_score": best.deal_score,
                "recommendation": best.recommendation or (best.verdict.value if hasattr(best.verdict, "value") else str(best.verdict)),
                "rating": best.offer.product_rating,
                "review_count": best.offer.review_count,
                "seller_name": best.offer.seller_name,
                "store": best.offer.store_name,
                "best_store": best.offer.store_name,
                "url": best.offer.url,
                "best_store_url": best.offer.url,
                "stores_count": in_mem.total_offers,
                "stores": [so.offer.store_name for so in in_mem.all_offers],
                "all_offers": offers_list,
                "total_cost": price,
                "shipping": 0.0,
                "availability": avail_val,
                "image_url": in_mem.image_url,
                "category": in_mem.category,
                "specs": in_mem.specs.model_dump() if hasattr(in_mem.specs, "model_dump") else (in_mem.specs or {}),
            })
            continue

        # 3. Look up in persistent DB catalog
        prod = db.get_product_by_variant_key(v_key)
        if prod:
            prod_dict = dict(prod)
            db_offers = db.get_offers_by_product(prod_dict["product_id"])
            offers_list = []
            for o in db_offers:
                o_d = dict(o)
                offers_list.append({
                    "store_name": o_d.get("store_name") or "Retailer",
                    "store_id": o_d.get("store_id") or "store",
                    "price": o_d.get("current_price"),
                    "mrp": o_d.get("mrp"),
                    "url": o_d.get("affiliate_url") or o_d.get("url") or "#",
                    "availability": o_d.get("availability") or "in_stock",
                    "seller_name": o_d.get("seller_name"),
                    "product_rating": o_d.get("seller_rating"),
                    "review_count": None,
                })

            best_offer = offers_list[0] if offers_list else None
            price = best_offer["price"] if best_offer and best_offer["price"] is not None else (prod_dict.get("median_90d") or 0.0)
            mrp = best_offer.get("mrp") if best_offer else None
            store_name = best_offer["store_name"] if best_offer else "Store"
            offer_url = best_offer["url"] if best_offer else "#"

            compared_items.append({
                "variant_key": v_key,
                "title": prod_dict["canonical_title"],
                "price": price,
                "mrp": mrp,
                "displayed_discount_pct": round(((mrp - price) / mrp) * 100) if mrp and price and mrp > price else None,
                "verified_discount_pct": None,
                "deal_score": prod_dict.get("deal_score"),
                "recommendation": prod_dict.get("recommendation") or "INSUFFICIENT_DATA",
                "rating": None,
                "review_count": None,
                "seller_name": best_offer.get("seller_name") if best_offer else None,
                "store": store_name,
                "best_store": store_name,
                "url": offer_url,
                "best_store_url": offer_url,
                "stores_count": len(offers_list),
                "stores": [o["store_name"] for o in offers_list],
                "all_offers": offers_list,
                "total_cost": price,
                "shipping": 0.0,
                "availability": best_offer["availability"] if best_offer else "in_stock",
                "image_url": prod_dict.get("image_url"),
                "category": prod_dict.get("category") or prod_dict.get("primary_category"),
                "specs": {
                    "brand": prod_dict.get("brand"),
                    "category": prod_dict.get("category") or prod_dict.get("primary_category"),
                    "storage": prod_dict.get("storage"),
                    "ram": prod_dict.get("ram"),
                    "color": prod_dict.get("color"),
                    "gpu": prod_dict.get("gpu"),
                    "screen_size": prod_dict.get("screen_size"),
                    "cpu": prod_dict.get("cpu"),
                },
            })
            continue

        # 4. Check client payload fallback
        c_item = client_map.get(v_key) or client_map.get(str(v_key).strip().lower())
        if c_item:
            title = c_item.get("title") or c_item.get("product_title") or v_key
            price = float(c_item.get("price") or c_item.get("current_price") or 0.0)
            mrp = float(c_item.get("mrp") or (price * 1.25 if price else 0.0))
            store = c_item.get("store") or c_item.get("store_name") or "Retailer"
            url = c_item.get("url") or c_item.get("store_url") or c_item.get("affiliate_url") or "#"
            img = c_item.get("image_url")
            score = c_item.get("deal_score")
            rec = c_item.get("recommendation") or "INSUFFICIENT_DATA"
            rating = float(c_item["rating"]) if c_item.get("rating") is not None else None
            rev_cnt = int(c_item["review_count"]) if c_item.get("review_count") is not None else None
            specs = dict(c_item.get("specs") or {})

            # Deterministically backfill key specs from title if absent
            for sk in ["ram", "storage", "battery", "camera", "display", "refresh_rate", "charging", "weight", "os", "network"]:
                if sk not in specs or not specs[sk]:
                    extracted = _extract_spec_from_title(title, sk)
                    if extracted:
                        specs[sk] = extracted

            all_offers = c_item.get("all_offers") or [{
                "store_name": store,
                "store_id": "store",
                "price": price,
                "mrp": mrp,
                "url": url,
                "availability": c_item.get("availability") or "in_stock",
                "seller_name": c_item.get("seller_name"),
                "product_rating": rating,
                "review_count": rev_cnt,
            }]

            compared_items.append({
                "variant_key": v_key,
                "title": title,
                "price": price,
                "mrp": mrp,
                "displayed_discount_pct": round(((mrp - price) / mrp) * 100) if mrp and price and mrp > price else None,
                "verified_discount_pct": c_item.get("verified_discount_pct"),
                "deal_score": score,
                "recommendation": rec,
                "rating": rating,
                "review_count": rev_cnt,
                "seller_name": c_item.get("seller_name"),
                "store": store,
                "best_store": store,
                "url": url,
                "best_store_url": url,
                "stores_count": len(all_offers),
                "stores": [o.get("store_name", "Store") for o in all_offers],
                "all_offers": all_offers,
                "total_cost": price,
                "shipping": 0.0,
                "availability": c_item.get("availability") or "in_stock",
                "image_url": img,
                "category": c_item.get("category"),
                "specs": specs,
            })

    if len(compared_items) < 2:
        raise HTTPException(status_code=400, detail="Could not find sufficient product data to compare those variants")

    return format_faceoff_comparison(compared_items)





@app.get("/api/v1/products/verify-url")
def verify_product_url(url: str = Query(..., description="Product URL to verify")):
    """SSRF-guarded URL verification endpoint."""
    validated = validate_product_url(url)
    return {"status": "valid", "url": validated}


@app.get("/api/v1/products/{variant_key}", response_model=None)
def get_product(variant_key: str):
    from .empirical_scorer import evaluate_empirical_deal_score, PriceObservation

    result = _last_results_index.get(variant_key)
    if result:
        res_dict = result.model_dump()
        best = result.best_offer
        emp_ev = getattr(best, "evidence", None) or {}
        emp_sub = getattr(best, "subscores", None) or {}
        res_dict.update({
            "dealScore": getattr(best, "empirical_deal_score", None),
            "recommendation": getattr(best, "recommendation", None) or "INSUFFICIENT_DATA",
            "confidence": getattr(best, "confidence_level", None) or "NONE",
            "confidenceScore": getattr(best, "confidence_score", None) or 0.0,
            "subscores": {
                "historicalPosition": emp_sub.get("historical_position"),
                "crossStoreSpread": emp_sub.get("cross_store_competitiveness"),
                "crossStoreCompetitiveness": emp_sub.get("cross_store_competitiveness"),
                "listingAuthenticity": emp_sub.get("reference_price_integrity"),
                "referencePriceIntegrity": emp_sub.get("reference_price_integrity"),
            },
            "evidence": {
                "rollingMedian90d": emp_ev.get("rolling_median_90d"),
                "historicalMin90d": emp_ev.get("historical_min_90d"),
                "historicalMax90d": emp_ev.get("historical_max_90d"),
                "q1": emp_ev.get("q1"),
                "q3": emp_ev.get("q3"),
                "marketMinPrice": emp_ev.get("market_min_price"),
                "priceDeltaVsMedianPct": emp_ev.get("price_delta_vs_median_pct"),
                "observationDays": emp_ev.get("observation_days", 0),
                "requiredDaysThreshold": 14,
                "distinctStores": emp_ev.get("distinct_stores", 0),
            },
            "summaryRationale": getattr(best, "summary_rationale", None) or best.explanation,
            "scoreUpdatedAt": datetime.now(timezone.utc).isoformat(),
        })
        return res_dict

    prod = db.get_product_by_id(variant_key) or db.get_product_by_variant_key(variant_key)
    if not prod:
        raise HTTPException(status_code=404, detail="Unknown variant_key, or it wasn't part of a recent search.")

    p_dict = dict(prod)
    actual_key = p_dict.get("variant_key", variant_key)
    rows = db.get_history(actual_key)
    obs = [
        PriceObservation(price=r["price"], mrp=r["mrp"], store_id="history", observed_at=datetime.fromisoformat(r["observed_at"]))
        for r in rows
    ]
    cur_price = p_dict.get("current_price") or (obs[-1].price if obs else 0.0)
    emp_res = evaluate_empirical_deal_score(current_price=cur_price, advertised_list_price=p_dict.get("mrp"), observations=obs)

    p_dict.update({
        "dealScore": emp_res.deal_score,
        "recommendation": emp_res.recommendation.value,
        "confidence": emp_res.confidence.value,
        "confidenceScore": emp_res.confidence_score,
        "subscores": {
            "historicalPosition": emp_res.subscores.historical_position,
            "crossStoreSpread": emp_res.subscores.cross_store_competitiveness,
            "crossStoreCompetitiveness": emp_res.subscores.cross_store_competitiveness,
            "listingAuthenticity": emp_res.subscores.reference_price_integrity,
            "referencePriceIntegrity": emp_res.subscores.reference_price_integrity,
        },
        "evidence": {
            "rollingMedian90d": emp_res.evidence.rolling_median_90d,
            "historicalMin90d": emp_res.evidence.historical_min_90d,
            "historicalMax90d": emp_res.evidence.historical_max_90d,
            "q1": emp_res.evidence.q1,
            "q3": emp_res.evidence.q3,
            "marketMinPrice": emp_res.evidence.market_min_price,
            "priceDeltaVsMedianPct": emp_res.evidence.price_delta_vs_median_pct,
            "observationDays": emp_res.evidence.observation_days,
            "requiredDaysThreshold": 14,
            "distinctStores": emp_res.evidence.distinct_stores,
        },
        "summaryRationale": emp_res.summary_rationale,
        "scoreUpdatedAt": emp_res.score_updated_at,
    })
    return p_dict


@app.get("/api/v1/products/{variant_key}/offers")
def get_offers(variant_key: str):
    result = _last_results_index.get(variant_key)
    if result:
        flat_offers = []
        for so in result.all_offers:
            o = so.offer if hasattr(so, "offer") else so
            avail = o.availability.value if hasattr(o.availability, "value") else str(o.availability)
            p = getattr(o, "final_price", getattr(o, "price", getattr(o, "current_price", 0.0)))
            flat_offers.append({
                "store_id": o.store_id,
                "store_name": o.store_name,
                "url": o.url,
                "affiliate_url": getattr(o, "affiliate_url", None),
                "current_price": p,
                "mrp": o.mrp,
                "availability": avail,
                "seller_name": o.seller_name,
                "seller_rating": o.seller_rating,
            })
        return {"variant_key": variant_key, "offers": flat_offers}
    prod = db.get_product_by_id(variant_key) or db.get_product_by_variant_key(variant_key)
    if prod:
        offers = db.get_offers_by_product(prod["product_id"])
        flat_offers = []
        for o in offers:
            d = dict(o)
            avail = d.get("availability")
            if hasattr(avail, "value"):
                avail = avail.value
            p = d.get("current_price") if d.get("current_price") is not None else d.get("price", 0.0)
            flat_offers.append({
                "store_id": d.get("store_id"),
                "store_name": d.get("store_name"),
                "url": d.get("url"),
                "affiliate_url": d.get("affiliate_url"),
                "current_price": p,
                "mrp": d.get("mrp"),
                "availability": avail,
                "seller_name": d.get("seller_name"),
                "seller_rating": d.get("seller_rating"),
            })
        return {"variant_key": variant_key, "offers": flat_offers}
    raise HTTPException(status_code=404, detail="Unknown variant_key, or it wasn't part of a recent search.")


class InvestigateUrlRequest(BaseModel):
    url: str


@app.post("/api/v1/investigate")
async def post_investigate(req: InvestigateUrlRequest, request: Request):
    client_ip = request.client.host if request.client else "127.0.0.1"
    from .services.investigation import start_investigation
    status_code, data = await start_investigation(req.url, client_ip=client_ip)
    return JSONResponse(status_code=status_code, content=data)


@app.get("/api/v1/investigate/{investigation_id}")
async def get_investigate(investigation_id: str):
    from .services.investigation import get_investigation_status
    status_code, data = get_investigation_status(investigation_id)
    return JSONResponse(status_code=status_code, content=data)


@app.get("/api/v1/products/{variant_key}/history")
def get_history(
    variant_key: str,
    days: int = 90,
    store_id: Optional[str] = None,
    window: Optional[int] = None,
):
    prod = db.get_product_by_id(variant_key)
    actual_key = prod["variant_key"] if prod else variant_key

    rows = db.get_history(actual_key)
    if not rows:
        raise HTTPException(status_code=404, detail="No price history recorded for this variant yet.")
    from .models import PricePoint
    from .pricing import predict_price_direction
    from .empirical_scorer import evaluate_empirical_deal_score, PriceObservation
    from .services.price_intel import compute_price_intel

    points = [
        PricePoint(
            price=r["price"],
            mrp=r["mrp"],
            observed_at=datetime.fromisoformat(r["observed_at"]),
            store_id=r["store_id"] if "store_id" in r.keys() else None,
            availability=r["availability"] if "availability" in r.keys() else "in_stock",
            seller_name=r["seller_name"] if "seller_name" in r.keys() else None,
        )
        for r in rows
    ]
    cur_p = points[-1].price if points else 0.0
    cur_mrp = points[-1].mrp if points else None
    stats = compute_history_stats(points)
    prediction = predict_price_direction(points, current_price=cur_p)

    # Trailing empirical observations
    obs = [
        PriceObservation(
            price=p.price,
            mrp=p.mrp,
            store_id=p.store_id or "history",
            observed_at=p.observed_at,
        )
        for p in points
    ]
    emp_res = evaluate_empirical_deal_score(current_price=cur_p, advertised_list_price=cur_mrp, observations=obs)

    # Filter points by real days
    effective_days = window if window is not None else days
    now = datetime.now(timezone.utc)
    cutoff_dt = now - timedelta(days=effective_days)
    filtered_points = [p for p in points if p.observed_at >= cutoff_dt]

    dumped_points = []
    for p in filtered_points:
        d = p.model_dump()
        d["date"] = p.date or p.observed_at.strftime("%Y-%m-%d")
        dumped_points.append(d)

    intel = compute_price_intel(
        variant_key=actual_key,
        store_id=store_id,
        current_price=cur_p,
        current_mrp=cur_mrp,
        now=now,
    )

    return {
        "variant_key": actual_key,
        "stats": stats,
        "prediction": prediction.model_dump(),
        "points": dumped_points,
        "daily": intel.get("daily_series", []),
        "windows": intel.get("windows", {}),
        "observed_days": stats.observed_days or stats.days_of_data,
        "scope": intel.get("scope", "store"),
        "dealScore": emp_res.deal_score,
        "recommendation": emp_res.recommendation.value,
        "confidence": emp_res.confidence.value,
        "confidenceScore": emp_res.confidence_score,
        "subscores": {
            "historicalPosition": emp_res.subscores.historical_position,
            "crossStoreSpread": emp_res.subscores.cross_store_competitiveness,
            "crossStoreCompetitiveness": emp_res.subscores.cross_store_competitiveness,
            "listingAuthenticity": emp_res.subscores.reference_price_integrity,
            "referencePriceIntegrity": emp_res.subscores.reference_price_integrity,
        },
        "evidence": {
            "rollingMedian90d": emp_res.evidence.rolling_median_90d,
            "historicalMin90d": emp_res.evidence.historical_min_90d,
            "historicalMax90d": emp_res.evidence.historical_max_90d,
            "q1": emp_res.evidence.q1,
            "q3": emp_res.evidence.q3,
            "marketMinPrice": emp_res.evidence.market_min_price,
            "priceDeltaVsMedianPct": emp_res.evidence.price_delta_vs_median_pct,
            "observationDays": emp_res.evidence.observation_days,
            "requiredDaysThreshold": 14,
            "distinctStores": emp_res.evidence.distinct_stores,
        },
        "summaryRationale": emp_res.summary_rationale,
        "scoreUpdatedAt": emp_res.score_updated_at,
    }


# ==========================================
# Deals Browsing Endpoints
# ==========================================

@app.get("/api/v1/deals")
def list_deals(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    category: Optional[str] = None,
    min_discount: Optional[float] = None,
    min_score: Optional[float] = None,
    sort_by: str = Query("deal_score_desc"),
    verified_only: bool = False,
):
    rows = db.get_deals_paginated(page, per_page, category, min_discount, min_score, sort_by, verified_only)
    total = db.count_deals(category, min_discount, min_score, verified_only)
    return {
        "deals": [db.format_deal_row(r) for r in rows],
        "total": total,
        "page": page,
        "per_page": per_page,
    }


@app.get("/api/v1/deals/trending")
def trending_deals():
    rows = db.get_deals_paginated(1, 20, sort_by="deal_score_desc")
    return {"deals": [db.format_deal_row(r) for r in rows]}


@app.get("/api/v1/deals/latest")
def latest_deals():
    rows = db.get_deals_paginated(1, 20, sort_by="freshness_desc")
    return {"deals": [db.format_deal_row(r) for r in rows]}


@app.get("/api/v1/deals/big-discounts")
def big_discount_deals(min_discount: float = 50.0):
    rows = db.get_deals_paginated(1, 50, min_discount=min_discount, sort_by="discount_desc")
    return {"deals": [db.format_deal_row(r) for r in rows]}


@app.get("/api/v1/deals/ending-soon")
def ending_soon_deals():
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=6)).isoformat()
    rows = db.get_deals_paginated(1, 50, sort_by="deal_score_desc", max_age_hours=72)
    fading = [db.format_deal_row(r) for r in rows if r["last_seen_at"] < cutoff]
    return {"deals": fading}


@app.get("/api/v1/deals/{deal_id}")
def deal_detail(deal_id: int):
    row = db.get_deal_by_id(deal_id)
    if not row:
        raise HTTPException(status_code=404, detail="Deal not found")
    return db.format_deal_row(row)



# ==========================================
# Categories Endpoints (Hierarchical Taxonomy)
# ==========================================

@app.get("/api/v1/categories")
@app.get("/api/categories")
def list_categories():
    rows = db.get_all_categories()
    if not rows:
        from .services.category_scanner import load_category_matrix
        try:
            matrix = load_category_matrix()
            for slug, info in matrix.items():
                db.upsert_category(slug, info.get("display_name", slug), info.get("icon", "🏷️"))
            rows = db.get_all_categories()
        except Exception:
            pass

    deal_counts = {}
    for r in rows:
        d = dict(r)
        deal_counts[d.get("slug")] = d.get("deal_count", 0)

    primary_categories_list = []
    for slug, cat_data in TAXONOMY.items():
        count = deal_counts.get(slug, 0)
        if count == 0:
            count = db.count_deals(primary_category=slug)
        primary_categories_list.append({
            "slug": slug,
            "display_name": cat_data["name"],
            "name": cat_data["name"],
            "tagline": cat_data.get("tagline", ""),
            "icon": cat_data.get("icon", "🏷️"),
            "deal_count": count,
            "subcategories": cat_data.get("subcategories", []),
            "stores": cat_data.get("stores", []),
            "attributes": cat_data.get("attributes", []),
        })

    all_categories = list(primary_categories_list)
    seen_slugs = {c["slug"] for c in all_categories}
    for r in rows:
        d = dict(r)
        if d.get("slug") not in seen_slugs:
            all_categories.append(d)
            seen_slugs.add(d.get("slug"))

    return {
        "categories": all_categories,
        "primary_categories": primary_categories_list,
        "total": len(all_categories),
    }


@app.get("/api/v1/categories/{slug}")
@app.get("/api/categories/{slug}")
def get_category_detail(slug: str):
    cat_data = get_category(slug)
    if not cat_data:
        raise HTTPException(status_code=404, detail="Category not found in taxonomy")
    total_deals = db.count_deals(primary_category=slug)
    return {
        "slug": slug,
        "name": cat_data["name"],
        "display_name": cat_data["name"],
        "tagline": cat_data.get("tagline", ""),
        "icon": cat_data.get("icon", "🏷️"),
        "subcategories": cat_data.get("subcategories", []),
        "stores": cat_data.get("stores", []),
        "attributes": cat_data.get("attributes", []),
        "deal_count": total_deals,
    }


_category_deals_cache: Dict[str, tuple[float, dict]] = {}
CATEGORY_DEALS_CACHE_TTL = 30.0  # seconds cache for category queries


@app.get("/api/v1/categories/{slug}/deals")
@app.get("/api/categories/{slug}/deals")
def category_deals(
    slug: str,
    subcategory: Optional[str] = Query(None, description="Optional subcategory slug filter"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    max_age_hours: Optional[int] = Query(None, description="Max deal age in hours"),
):
    cache_key = f"{slug}:{subcategory or ''}:{page}:{per_page}"
    now = time.time()
    cached = _category_deals_cache.get(cache_key)
    if cached and (now - cached[0]) < CATEGORY_DEALS_CACHE_TTL:
        return cached[1]

    try:
        rows = db.get_deals_paginated(page, per_page, primary_category=slug, subcategory=subcategory, max_age_hours=max_age_hours)
        total = db.count_deals(primary_category=slug, subcategory=subcategory, max_age_hours=max_age_hours)
        result = {
            "category": slug,
            "subcategory": subcategory,
            "deals": [db.format_deal_row(r) for r in rows],
            "total": total,
            "page": page,
            "per_page": per_page,
        }
        _category_deals_cache[cache_key] = (now, result)
        return result
    except Exception as exc:
        logger.error("[Category Deals] Error querying category %s deals: %s", slug, exc)
        if cached:
            logger.info("[Category Deals] Serving stale cached deals for %s due to error", slug)
            return cached[1]
        return {
            "category": slug,
            "subcategory": subcategory,
            "deals": [],
            "total": 0,
            "page": page,
            "per_page": per_page,
            "error": "Temporarily unable to query deals database",
        }


# ==========================================
# Price Tracking & Watchlist Endpoints (Step 4)
# ==========================================

from pydantic import BaseModel, Field

class PriceAlertRequest(BaseModel):
    variant_key: str
    product_title: str
    target_price: float = Field(..., gt=0)
    current_price: float = Field(..., gt=0)
    store_id: Optional[str] = None


@app.post("/api/v1/tracking")
def set_price_alert(
    req: PriceAlertRequest,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Register or update a user target-price tracking rule."""
    session_id = x_session_id or "default"
    alert = db.create_price_alert(
        variant_key=req.variant_key,
        product_title=req.product_title,
        target_price=req.target_price,
        current_price=req.current_price,
        store_id=req.store_id,
        session_id=session_id,
    )
    return {"status": "success", "alert": alert}


@app.get("/api/v1/tracking/{variant_key}")
def get_price_alert(
    variant_key: str,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Check if a variant is actively tracked."""
    session_id = x_session_id or "default"
    alert = db.get_price_alert(variant_key, session_id=session_id)
    return {"tracked": bool(alert), "alert": alert}


@app.get("/api/v1/tracking")
def list_price_alerts(
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """List all tracked prices."""
    alerts = db.get_all_price_alerts(session_id=x_session_id)
    return {"alerts": alerts, "total": len(alerts)}


@app.delete("/api/v1/tracking/{variant_key}")
def delete_price_alert(
    variant_key: str,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Delete an active price tracking rule."""
    session_id = x_session_id or "default"
    deleted = db.delete_price_alert(variant_key, session_id=session_id)
    return {"status": "deleted" if deleted else "not_found", "variant_key": variant_key}



# ==========================================
# Source Health Endpoint (Phase 4)
# ==========================================

@app.get("/api/v1/source-health", response_model=List[SourceHealthDetail])
def get_source_health_public():
    """Return persistent scraper health status for all retailers."""
    rows = db.get_source_health_all()
    return [SourceHealthDetail.model_validate(r) for r in rows]


# ==========================================
# Admin & Health Endpoints
# ==========================================

@app.get("/api/v1/admin/dashboard", dependencies=[Depends(require_admin_key)])
def admin_dashboard():
    return db.get_admin_dashboard_stats()


@app.get("/api/v1/admin/source-health", dependencies=[Depends(require_admin_key)])
async def source_health_all():
    rows = db.get_source_health_all()
    return {"sources": [dict(r) for r in rows]}


@app.get("/api/v1/admin/deals-today", dependencies=[Depends(require_admin_key)])
def admin_deals_today():
    return db.get_deal_stats_today()


@app.get("/api/v1/admin/store-health", dependencies=[Depends(require_admin_key)])
async def store_health():
    adapters = real_adapters()
    health = []
    for a in adapters:
        result = await a.search("iphone")
        health.append(
            {
                "store_id": a.store_id,
                "store_name": a.store_name,
                "status": result.status,
                "response_time_ms": result.response_time_ms,
            }
        )
    return {"stores": health, "checked_at": datetime.now(timezone.utc).isoformat()}


@app.post("/api/v1/admin/purge-mock-data", dependencies=[Depends(require_admin_key)])
def purge_mock_data():
    """Manually purge any remaining mock/test URLs from the database.

    This runs automatically at startup; call this endpoint if you want to
    trigger it on-demand (e.g. after importing old fixture data).
    """
    deleted = db.purge_mock_urls()
    return {
        "status": "ok",
        "rows_deleted": deleted,
        "message": f"Purged {deleted} stale mock/test records from search_cache and seen_deals.",
    }




@app.get("/api/v1/admin/image-stats", dependencies=[Depends(require_admin_key)])
def admin_image_stats():
    return db.get_deal_image_stats()


@app.post("/api/v1/admin/backfill-images", dependencies=[Depends(require_admin_key)])
async def admin_backfill_images(batch_size: int = Query(50, ge=1, le=200)):
    from .services.image_extractor import backfill_deals_images
    result = await backfill_deals_images(batch_size=batch_size)
    return result


@app.get("/api/v1/scheduler/status", response_model=SchedulerStatus)
def scheduler_status():
    from .services.scheduler import get_scheduler_status
    return get_scheduler_status()


@app.get("/api/v1/scheduler/scan-state")
def scheduler_scan_state():
    from .services.scheduler import get_scan_state
    return {"state": get_scan_state()}


@app.post("/api/v1/scheduler/trigger-scan", dependencies=[Depends(require_admin_key)])
async def trigger_scan():
    import asyncio
    from .services.scheduler import deal_scan_job, get_scan_state
    if get_scan_state() == "RUNNING":
        return {"status": "already_running", "message": "Deal scan is already running in background."}
    asyncio.create_task(deal_scan_job())
    return {"status": "started", "message": "Deal scan initiated in background independently."}


@app.get("/api/v1/health")
def health():
    return {"status": "ok", "live_scrapers": True}


@app.get("/api/v1/health/ai-providers")
async def ai_provider_health():
    """
    Returns health status of AI providers, including the self-hosted Qwen3-8B.
    Uses a short cached probe – does NOT continuously poll the GPU server.
    Timeout per probe is 8 seconds to avoid blocking the health endpoint.
    """
    import asyncio as _asyncio
    from .ai.providers.self_hosted_qwen_provider import check_qwen_health
    from .ai.health import circuit_registry

    # Run Qwen health check with a conservative timeout
    try:
        qwen_status = await _asyncio.wait_for(
            check_qwen_health(timeout_seconds=8.0),
            timeout=10.0,
        )
    except _asyncio.TimeoutError:
        qwen_status = {
            "provider": "self_hosted_qwen",
            "status": "unavailable",
            "detail": "Health probe timed out at the backend level.",
            "latency_ms": 0,
        }
    except Exception as exc:
        qwen_status = {
            "provider": "self_hosted_qwen",
            "status": "unavailable",
            "detail": f"Health probe error: {type(exc).__name__}",
            "latency_ms": 0,
        }

    # Cloud provider circuit-breaker states (no network calls needed)
    circuit_states = circuit_registry.get_all_status()

    return {
        "status": "ok",
        "primary_provider": {
            "name": "self_hosted_qwen",
            "role": "PRIMARY",
            **qwen_status,
        },
        "fallback_providers": {
            "nvidia": {"role": "FALLBACK", "status": circuit_states.get("nvidia", "available")},
            "groq": {"role": "FALLBACK", "status": circuit_states.get("groq", "available")},
            "openrouter": {"role": "FALLBACK", "status": circuit_states.get("openrouter", "available")},
            "opencode": {"role": "FALLBACK", "status": circuit_states.get("opencode", "available")},
        },
        "self_hosted_qwen": qwen_status,
        "cloud_provider_circuits": circuit_states,
    }


_frontend_dir = Path(__file__).resolve().parent.parent.parent / "frontend"
if _frontend_dir.exists():
    @app.get("/search", include_in_schema=False)
    @app.get("/category/{slug}", include_in_schema=False)
    async def serve_spa_route():
        index_file = _frontend_dir / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file))
        raise HTTPException(status_code=404, detail="Frontend index.html not found")

    app.mount("/", StaticFiles(directory=str(_frontend_dir), html=True), name="frontend")

