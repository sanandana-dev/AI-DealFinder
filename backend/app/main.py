from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import db
from .orchestrator import real_adapters, run_search, run_search_with_fallback
from .services.unified_search import unified_search_service
from .models import SchedulerStatus, SearchResponse, VariantResult
from .pricing import compute_history_stats

import urllib.parse
from fastapi import Header

app = FastAPI(
    title="DealFinder API",
    description="Search engine focused on finding genuinely-verified best deals across stores.",
    version="0.1.0",
)

origins = [
    "https://isroot.in",
    "https://www.isroot.in",
    "http://localhost:3000",
    "http://localhost:8000",
    "http://localhost:5500",
    "http://127.0.0.1:8000",
    "http://127.0.0.1:5500",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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


@app.on_event("startup")
def _startup() -> None:
    db.init_db()


import time

@app.get("/api/v1/search", response_model=SearchResponse)
async def search(
    q: str = Query(..., min_length=2, description="Natural language search query"),
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    brand: Optional[str] = None,
    min_deal_score: Optional[float] = None,
    sort_by: str = Query("deal_score_desc", pattern="^(deal_score_desc|price_asc|freshness_desc)$"),
):
    start_time = time.perf_counter()
    response = await run_search_with_fallback(q)
    response.search_time_ms = int((time.perf_counter() - start_time) * 1000)

    # Query-param overrides layered on top of NL-parsed intent, applied
    # post-hoc so caching stays keyed on the raw query text.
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
        results = sorted(results, key=lambda r: r.best_offer.deal_score if r.best_offer.deal_score is not None else -1.0, reverse=True)

    response.results = results
    response.total_matches = len(results)

    if not response.products and results:
        from .orchestrator import _build_unified_products
        response.products = _build_unified_products(results)

    # Filter canonical products to align with filtered results
    filtered_keys = {r.variant_key for r in results}
    response.products = [p for p in response.products if p.variant_key in filtered_keys]
    if response.products:
        response.best_price = min((p.price for p in response.products), default=None)
        response.stores_compared = len({so.store_id for p in response.products for so in p.all_store_offers})

    for r in results:
        _last_results_index[r.variant_key] = r

    return response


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
        return {"variant_key": variant_key, "offers": result.all_offers}
    prod = db.get_product_by_id(variant_key) or db.get_product_by_variant_key(variant_key)
    if prod:
        offers = db.get_offers_by_product(prod["product_id"])
        return {"variant_key": variant_key, "offers": [dict(o) for o in offers]}
    raise HTTPException(status_code=404, detail="Unknown variant_key, or it wasn't part of a recent search.")


@app.get("/api/v1/products/{variant_key}/history")
def get_history(variant_key: str, days: int = 90):
    prod = db.get_product_by_id(variant_key)
    actual_key = prod["variant_key"] if prod else variant_key

    rows = db.get_history(actual_key)
    if not rows:
        raise HTTPException(status_code=404, detail="No price history recorded for this variant yet.")
    from .models import PricePoint
    from .pricing import predict_price_direction
    from .empirical_scorer import evaluate_empirical_deal_score, PriceObservation

    points = [
        PricePoint(price=r["price"], mrp=r["mrp"], observed_at=datetime.fromisoformat(r["observed_at"]))
        for r in rows
    ]
    stats = compute_history_stats(points)
    prediction = predict_price_direction(points)

    # Trailing empirical observations
    obs = [
        PriceObservation(price=p.price, mrp=p.mrp, store_id="history", observed_at=p.observed_at)
        for p in points
    ]
    cur_p = points[-1].price if points else 0.0
    cur_mrp = points[-1].mrp if points else None
    emp_res = evaluate_empirical_deal_score(current_price=cur_p, advertised_list_price=cur_mrp, observations=obs)

    return {
        "variant_key": actual_key,
        "stats": stats,
        "prediction": prediction.model_dump(),
        "points": [p.model_dump() for p in points[-days:]],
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
    rows = db.get_deals_paginated(1, 50, sort_by="deal_score_desc")
    fading = [db.format_deal_row(r) for r in rows if r["last_seen_at"] < cutoff]
    return {"deals": fading}


@app.get("/api/v1/deals/{deal_id}")
def deal_detail(deal_id: int):
    row = db.get_deal_by_id(deal_id)
    if not row:
        raise HTTPException(status_code=404, detail="Deal not found")
    return db.format_deal_row(row)



# ==========================================
# Categories Endpoints
# ==========================================

@app.get("/api/v1/categories")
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
    return {"categories": [dict(r) for r in rows]}


@app.get("/api/v1/categories/{slug}/deals")
def category_deals(slug: str, page: int = Query(1, ge=1), per_page: int = Query(20, ge=1, le=100)):
    rows = db.get_deals_paginated(page, per_page, category=slug)
    total = db.count_deals(category=slug)
    return {"category": slug, "deals": [db.format_deal_row(r) for r in rows], "total": total, "page": page, "per_page": per_page}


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
# Admin & Health Endpoints
# ==========================================

@app.get("/api/v1/admin/dashboard")
def admin_dashboard():
    return db.get_admin_dashboard_stats()


@app.get("/api/v1/admin/source-health")
async def source_health_all():
    rows = db.get_source_health_all()
    return {"sources": [dict(r) for r in rows]}


@app.get("/api/v1/admin/deals-today")
def admin_deals_today():
    return db.get_deal_stats_today()


@app.get("/api/v1/admin/store-health")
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


@app.get("/api/v1/admin/purge-mock-data")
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


@app.get("/api/v1/admin/image-stats")
def admin_image_stats():
    return db.get_deal_image_stats()


@app.post("/api/v1/admin/backfill-images")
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


@app.post("/api/v1/scheduler/trigger-scan")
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


_frontend_dir = Path(__file__).resolve().parent.parent.parent / "frontend"
if _frontend_dir.exists():
    app.mount("/", StaticFiles(directory=str(_frontend_dir), html=True), name="frontend")

