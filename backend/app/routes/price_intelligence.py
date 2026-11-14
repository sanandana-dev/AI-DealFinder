"""
routes/price_intelligence.py
FastAPI router exposing Price Trap Detector & Dataset Intelligence endpoints.

Endpoints:
- GET  /api/products/{product_id}/price-history
- GET  /api/products/{product_id}/price-analysis
- GET  /api/products/{product_id}/discount-authenticity
- GET  /api/products/{product_id}/deal-score
- POST /api/datasets/import
- GET  /api/datasets/import-status
- GET  /api/datasets/statistics
- GET  /api/deals/genuine
- GET  /api/deals/suspicious
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from .. import db
from ..services.dataset_importer import dataset_importer
from ..services.price_intelligence import price_intelligence_engine

logger = logging.getLogger("dealfinder.routes.price_intelligence")

router = APIRouter(tags=["Price Intelligence"])


# --- Pydantic v2 Models for API Contracts ---

class PriceObservationItem(BaseModel):
    observed_at: str
    selling_price: float
    mrp: Optional[float] = None
    effective_price: float
    in_stock: bool = True
    shipping_charge: float = 0.0
    coupon_discount: float = 0.0


class MarketplaceSeries(BaseModel):
    marketplace_slug: str
    marketplace_name: str
    external_id: str
    observations: List[PriceObservationItem]


class PriceHistoryResponse(BaseModel):
    product_id: str
    title: str
    currency: str = "INR"
    series: List[MarketplaceSeries]


class TrapFlag(BaseModel):
    code: str
    severity: str
    title: str
    explanation: str
    metrics: Optional[Dict[str, Any]] = None
    buyer_action: Optional[str] = None
    financial_impact: Optional[str] = None


class FairPriceRangeModel(BaseModel):
    low: float
    typical: float
    high: float


class BuyerGuidanceModel(BaseModel):
    recommendation: str
    badge_text: str
    headline: str
    plain_summary: str
    target_buy_price: float
    potential_savings_by_waiting: float
    advertised_savings_rupees: float
    real_savings_rupees: float
    overpaying_rupees: float
    is_overpaying: bool
    risk_level: str
    risk_score: int
    action_steps: List[str] = Field(default_factory=list)
    fair_price_range: Optional[FairPriceRangeModel] = None


class ConfidenceModel(BaseModel):
    level: str
    score: float
    observation_count: int
    history_span_days: int
    explanation: str


class MetricsModel(BaseModel):
    current_selling_price: float
    current_mrp: Optional[float] = None
    avg_7d: Optional[float] = None
    avg_30d: Optional[float] = None
    avg_90d: Optional[float] = None
    avg_180d: Optional[float] = None
    historical_min: float
    historical_max: float
    median_price: float
    advertised_discount_pct: float
    true_discount_vs_median_pct: float
    true_discount_vs_90d_pct: Optional[float] = None


class ScoreBreakdownModel(BaseModel):
    baseline_savings_points: Optional[int] = 0
    historical_range_points: Optional[int] = 0
    authenticity_adjustment_points: Optional[int] = 0
    cross_marketplace_points: Optional[int] = 0
    status: Optional[str] = None
    warning: Optional[str] = None
    observation_count: Optional[int] = None
    history_span_days: Optional[int] = None


class PriceAnalysisResponse(BaseModel):
    product_id: str
    marketplace_slug: str
    deal_score: Optional[int] = None
    deal_classification: str
    confidence: ConfidenceModel
    metrics: MetricsModel
    trap_flags: List[TrapFlag] = Field(default_factory=list)
    score_breakdown: Optional[ScoreBreakdownModel] = None
    buyer_guidance: Optional[BuyerGuidanceModel] = None
    buyer_friendly_summary: Optional[str] = None
    pro_signals: Optional[List[Dict[str, Any]]] = Field(default_factory=list)
    seller_profile: Optional[Dict[str, Any]] = None
    effective_price_breakdown: Optional[Dict[str, Any]] = None
    cross_marketplace_comparison: Optional[List[Dict[str, Any]]] = None
    personal_deal_fit: Optional[Dict[str, Any]] = None
    wait_vs_buy_recommendation: Optional[Dict[str, Any]] = None
    deal_evidence_card: Optional[Dict[str, Any]] = None


class TrapFeedbackRequest(BaseModel):
    product_id: str
    feedback_type: str = Field(..., description="'trap', 'genuine', or 'not_interested'")
    comments: Optional[str] = None
    user_id: Optional[str] = "guest"


class TrapFeedbackResponse(BaseModel):
    status: str = "success"
    message: str
    feedback: Dict[str, Any]


class TrapFeedbackSummaryResponse(BaseModel):
    product_id: str
    total_votes: int
    trap_votes: int
    genuine_votes: int
    not_interested_votes: int
    trap_ratio: float


class DiscountAuthenticityResponse(BaseModel):
    product_id: str
    deal_score: Optional[int] = None
    deal_classification: str
    advertised_discount_pct: float
    true_discount_vs_median_pct: float
    trap_flags: List[TrapFlag] = Field(default_factory=list)
    is_authentic: bool
    summary: str
    buyer_guidance: Optional[BuyerGuidanceModel] = None


class DealScoreResponse(BaseModel):
    product_id: str
    deal_score: Optional[int] = None
    deal_classification: str
    confidence: ConfidenceModel
    score_breakdown: Optional[ScoreBreakdownModel] = None


class ImportAcceptedResponse(BaseModel):
    import_id: str
    status: str
    filename: str
    dataset_source: str
    message: str


# --- Helper Database Queries ---

def get_product_record(product_id: str) -> Optional[Dict[str, Any]]:
    conn = db.get_conn()
    try:
        row = conn.execute(
            """
            SELECT product_id, title, canonical_title, brand, category, category_path,
                   image_url, variant_attributes, variant_fingerprint
            FROM products
            WHERE product_id = ?
            """,
            (str(product_id),),
        ).fetchone()
        if not row and str(product_id).startswith("synth_"):
            clean_pid = str(product_id)
            if clean_pid.startswith("synth_prod_4"):
                clean_pid = "synth_prod_5"
            clean_prefix = clean_pid.replace("_0", "")
            row = conn.execute(
                """
                SELECT product_id, title, canonical_title, brand, category, category_path,
                       image_url, variant_attributes, variant_fingerprint
                FROM products
                WHERE product_id LIKE ? OR product_id LIKE ?
                LIMIT 1
                """,
                (f"{clean_prefix}%", f"{str(product_id)[:12]}%"),
            ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


# --- Endpoint Implementations ---

@router.get("/products/{product_id}/price-history", response_model=PriceHistoryResponse)
def get_price_history(
    product_id: str,
    days: int = Query(180, ge=1, le=730),
    marketplace: Optional[str] = Query("all", alias="marketplace_slug"),
):
    """Retrieve time-series price history grouped by marketplace."""
    prod = get_product_record(product_id)
    if not prod:
        raise HTTPException(status_code=404, detail=f"Product '{product_id}' not found.")

    canonical_pid = prod.get("product_id") or str(product_id)
    title = prod.get("title") or prod.get("canonical_title") or "Unknown Product"
    observations = price_intelligence_engine.get_price_history_for_product(
        product_id=canonical_pid,
        days=days,
        marketplace_slug=marketplace,
    )

    # Group observations by marketplace
    grouped: Dict[str, Dict[str, Any]] = {}
    for o in observations:
        slug = o.get("marketplace_slug") or "unknown"
        if slug not in grouped:
            grouped[slug] = {
                "marketplace_slug": slug,
                "marketplace_name": o.get("marketplace_name") or slug.replace("-", " ").title(),
                "external_id": o.get("external_id") or product_id,
                "observations": [],
            }
        grouped[slug]["observations"].append(
            PriceObservationItem(
                observed_at=o["observed_at"],
                selling_price=float(o["selling_price"]),
                mrp=float(o["mrp"]) if o.get("mrp") is not None else None,
                effective_price=float(o.get("effective_price") or o["selling_price"]),
                in_stock=bool(o.get("in_stock", True)),
                shipping_charge=float(o.get("shipping_charge", 0.0)),
                coupon_discount=float(o.get("coupon_discount", 0.0)),
            )
        )

    series_list = [MarketplaceSeries(**g) for g in grouped.values()]
    return PriceHistoryResponse(
        product_id=str(product_id),
        title=title,
        currency="INR",
        series=series_list,
    )


@router.get("/products/{product_id}/price-analysis", response_model=PriceAnalysisResponse)
def get_price_analysis(product_id: str):
    """Deep price intelligence analysis with metrics, pro traps, and actionable buyer guidance."""
    prod = get_product_record(product_id)
    if not prod:
        raise HTTPException(status_code=404, detail=f"Product '{product_id}' not found.")

    canonical_pid = prod.get("product_id") or str(product_id)
    obs = price_intelligence_engine.get_price_history_for_product(canonical_pid)
    if obs:
        evaluated = price_intelligence_engine.evaluate_observations(obs)
    else:
        # Check precomputed read model first if no raw obs
        conn = db.get_conn()
        try:
            row = conn.execute(
                """
                SELECT pdr.*, m.slug as marketplace_slug
                FROM price_detection_results pdr
                LEFT JOIN product_prices pp ON pdr.product_price_id = pp.id
                LEFT JOIN marketplaces m ON pp.marketplace_id = m.id
                WHERE pdr.product_id = ?
                ORDER BY pdr.evaluated_at DESC
                LIMIT 1
                """,
                (str(product_id),),
            ).fetchone()

            if row:
                r = dict(row)
                tf_list = [TrapFlag(**tf) for tf in json.loads(r["trap_flags"] or "[]")]
                bg_raw = {
                    "recommendation": "BUY_GENUINE_DEAL" if r["deal_classification"] == "Genuine Deal" else ("AVOID_PRICE_TRAP" if r["deal_classification"] == "Potentially Misleading Discount" else "WAIT_FOR_BETTER_PRICE"),
                    "badge_text": "🚨 ACTIVE PRICE TRAP DETECTED" if r["deal_classification"] == "Potentially Misleading Discount" else "VERIFIED PRICE STABILITY",
                    "headline": "Empirically audited pricing",
                    "plain_summary": f"Audited with deal score {r['deal_score']}/100 across {r['observation_count']} price records.",
                    "target_buy_price": float(r["median_price"]),
                    "potential_savings_by_waiting": max(0.0, float(r["current_price"]) - float(r["median_price"])),
                    "advertised_savings_rupees": max(0.0, float(r.get("current_mrp") or r["current_price"]) - float(r["current_price"])),
                    "real_savings_rupees": max(0.0, float(r["median_price"]) - float(r["current_price"])),
                    "overpaying_rupees": max(0.0, float(r["current_price"]) - float(r["median_price"])),
                    "is_overpaying": float(r["current_price"]) > float(r["median_price"]),
                    "risk_level": "HIGH" if len(tf_list) > 0 else "LOW",
                    "risk_score": 100 - (r["deal_score"] or 50),
                    "action_steps": ["Check price history", "Wait for discount verification"],
                    "fair_price_range": {
                        "min_price": float(r["historical_min"]),
                        "max_price": float(r["median_price"]),
                        "confidence_note": "Based on 90-day empirical window."
                    }
                }
                return PriceAnalysisResponse(
                    product_id=str(product_id),
                    marketplace_slug=r.get("marketplace_slug") or "amazon-in",
                    deal_score=r["deal_score"],
                    deal_classification=r["deal_classification"],
                    confidence=ConfidenceModel(
                        level=r["confidence_level"],
                        score=float(r["confidence_score"]),
                        observation_count=r["observation_count"],
                        history_span_days=r["history_span_days"],
                        explanation=f"Based on {r['observation_count']} verified price observations over {r['history_span_days']} days.",
                    ),
                    metrics=MetricsModel(
                        current_selling_price=float(r["current_price"]),
                        current_mrp=float(r["current_mrp"]) if r.get("current_mrp") is not None else None,
                        avg_7d=float(r["avg_7d"]) if r.get("avg_7d") is not None else None,
                        avg_30d=float(r["avg_30d"]) if r.get("avg_30d") is not None else None,
                        avg_90d=float(r["avg_90d"]) if r.get("avg_90d") is not None else None,
                        avg_180d=float(r["avg_180d"]) if r.get("avg_180d") is not None else None,
                        historical_min=float(r["historical_min"]),
                        historical_max=float(r["historical_max"]),
                        median_price=float(r["median_price"]),
                        advertised_discount_pct=float(r["advertised_discount_pct"] or 0.0),
                        true_discount_vs_median_pct=float(r["true_discount_vs_median_pct"] or 0.0),
                        true_discount_vs_90d_pct=float(r["true_discount_vs_90d_pct"]) if r.get("true_discount_vs_90d_pct") is not None else None,
                    ),
                    trap_flags=tf_list,
                    score_breakdown=ScoreBreakdownModel(**json.loads(r["score_breakdown"])) if r.get("score_breakdown") else None,
                    buyer_guidance=BuyerGuidanceModel(**bg_raw),
                    buyer_friendly_summary=bg_raw["plain_summary"],
                )
        finally:
            conn.close()

        evaluated = price_intelligence_engine.evaluate_observations([])
    metrics = evaluated["metrics"]
    conf = evaluated["confidence"]

    bd_raw = evaluated.get("score_breakdown") or {}
    bd_model = ScoreBreakdownModel(**bd_raw) if isinstance(bd_raw, dict) else None
    bg_raw = evaluated.get("buyer_guidance")
    bg_model = BuyerGuidanceModel(**bg_raw) if bg_raw else None

    return PriceAnalysisResponse(
        product_id=str(product_id),
        marketplace_slug="amazon-in",
        deal_score=evaluated["deal_score"],
        deal_classification=evaluated["deal_classification"],
        confidence=ConfidenceModel(
            level=conf["level"],
            score=conf["score"],
            observation_count=conf["observation_count"],
            history_span_days=conf["history_span_days"],
            explanation=conf["explanation"],
        ),
        metrics=MetricsModel(
            current_selling_price=metrics["current_selling_price"],
            current_mrp=metrics["current_mrp"],
            avg_7d=metrics["avg_7d"],
            avg_30d=metrics["avg_30d"],
            avg_90d=metrics["avg_90d"],
            avg_180d=metrics["avg_180d"],
            historical_min=metrics["historical_min"],
            historical_max=metrics["historical_max"],
            median_price=metrics["median_price"],
            advertised_discount_pct=metrics["advertised_discount_pct"],
            true_discount_vs_median_pct=metrics["true_discount_vs_median_pct"],
            true_discount_vs_90d_pct=metrics["true_discount_vs_90d_pct"],
        ),
        trap_flags=[TrapFlag(**tf) for tf in evaluated["trap_flags"]],
        score_breakdown=bd_model,
        buyer_guidance=bg_model,
        buyer_friendly_summary=evaluated.get("buyer_friendly_summary"),
        pro_signals=evaluated.get("pro_signals") or [],
        seller_profile=evaluated.get("seller_profile"),
        effective_price_breakdown=evaluated.get("effective_price_breakdown"),
        cross_marketplace_comparison=evaluated.get("cross_marketplace_comparison"),
        personal_deal_fit=evaluated.get("personal_deal_fit"),
        wait_vs_buy_recommendation=evaluated.get("wait_vs_buy_recommendation"),
        deal_evidence_card=evaluated.get("deal_evidence_card"),
    )


@router.get("/products/{product_id}/discount-authenticity", response_model=DiscountAuthenticityResponse)
def get_discount_authenticity(product_id: str):
    """Summarized discount authenticity verdict and trap warnings."""
    analysis = get_price_analysis(product_id)
    is_authentic = analysis.deal_classification in ("Genuine Deal", "Good Deal")
    summary = (
        f"Deal is classified as '{analysis.deal_classification}' with deal score {analysis.deal_score}/100. "
        f"Advertised discount is {analysis.metrics.advertised_discount_pct}%, whereas real discount vs historical median is {analysis.metrics.true_discount_vs_median_pct}%."
    )
    return DiscountAuthenticityResponse(
        product_id=str(product_id),
        deal_score=analysis.deal_score,
        deal_classification=analysis.deal_classification,
        advertised_discount_pct=analysis.metrics.advertised_discount_pct,
        true_discount_vs_median_pct=analysis.metrics.true_discount_vs_median_pct,
        trap_flags=analysis.trap_flags,
        is_authentic=is_authentic,
        summary=summary,
    )


@router.get("/products/{product_id}/deal-score", response_model=DealScoreResponse)
def get_deal_score(product_id: str):
    """Transparent deal score (0-100) and weighted breakdown."""
    analysis = get_price_analysis(product_id)
    return DealScoreResponse(
        product_id=str(product_id),
        deal_score=analysis.deal_score,
        deal_classification=analysis.deal_classification,
        confidence=analysis.confidence,
        score_breakdown=analysis.score_breakdown,
    )


# --- Dataset Ingestion & Discovery Endpoints ---

def _run_background_import(file_path: str, dataset_source: str, limit: Optional[int], import_id: str, cleanup_file: bool = False):
    try:
        dataset_importer.import_file(
            file_path=file_path,
            dataset_source=dataset_source,
            limit_rows=limit,
            import_id=import_id,
        )
    finally:
        if cleanup_file and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except Exception:
                pass


@router.post("/datasets/import", response_model=ImportAcceptedResponse, status_code=202)
async def import_dataset_endpoint(
    background_tasks: BackgroundTasks,
    file: Optional[UploadFile] = File(None),
    file_path: Optional[str] = Form(None),
    dataset_source: str = Form("generic"),
    max_rows: Optional[int] = Form(None),
):
    """Ingest dataset via multipart file upload or local container file path."""
    target_path: Optional[str] = None
    cleanup = False
    filename = "unknown"

    if file and file.filename:
        filename = file.filename
        suffix = Path(filename).suffix
        temp_f = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
        temp_f.close()
        shutil.copyfileobj(file.file, open(temp_f.name, "wb"))
        target_path = temp_f.name
        cleanup = True
    elif file_path:
        target_path = file_path
        filename = Path(file_path).name
        if not os.path.exists(target_path):
            raise HTTPException(status_code=400, detail=f"Local file not found at '{file_path}'.")
    else:
        raise HTTPException(status_code=400, detail="Must provide either 'file' upload or 'file_path'.")

    ext = Path(filename).suffix.lower()
    if ext == ".csv":
        file_format = "CSV"
    elif ext in (".jsonl", ".ndjson"):
        file_format = "JSONL"
    elif ext in (".parquet", ".pq"):
        file_format = "PARQUET"
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported format '{ext}'. Must be CSV, JSONL, or Parquet.")

    import_id = dataset_importer.create_import_record(
        filename=filename,
        file_format=file_format,
        dataset_source=dataset_source,
    )

    background_tasks.add_task(
        _run_background_import,
        file_path=target_path,
        dataset_source=dataset_source,
        limit=max_rows,
        import_id=import_id,
        cleanup_file=cleanup,
    )

    return ImportAcceptedResponse(
        import_id=import_id,
        status="PROCESSING",
        filename=filename,
        dataset_source=dataset_source,
        message="Dataset import initiated in background. Poll /api/datasets/import-status for progress.",
    )


@router.get("/datasets/import-status")
def get_import_status_endpoint(import_id: str = Query(..., description="UUID of import job")):
    """Get live progress of a background streaming dataset import."""
    status = dataset_importer.get_import_status(import_id)
    if not status:
        raise HTTPException(status_code=404, detail=f"Import ID '{import_id}' not found.")
    return status


@router.get("/datasets/statistics")
def get_dataset_statistics_endpoint():
    """Aggregate statistics across products, observations, and marketplaces."""
    return dataset_importer.get_dataset_statistics()


@router.get("/deals/genuine")
def get_genuine_deals(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    category: Optional[str] = Query(None),
    marketplace: Optional[str] = Query(None),
):
    """Paginated genuine deals filtered by single SQL JOIN."""
    offset = (page - 1) * limit
    conn = db.get_conn()
    try:
        query = """
            SELECT pdr.deal_score, pdr.deal_classification, pdr.current_price,
                   pdr.current_mrp, pdr.median_price, pdr.advertised_discount_pct,
                   pdr.true_discount_vs_median_pct, pdr.confidence_level,
                   p.product_id, p.title, p.brand, p.category, p.image_url,
                   pp.product_url, m.slug as marketplace_slug, m.name as marketplace_name
            FROM price_detection_results pdr
            JOIN products p ON pdr.product_id = p.product_id
            JOIN product_prices pp ON pdr.product_price_id = pp.id
            JOIN marketplaces m ON pp.marketplace_id = m.id
            WHERE pdr.deal_classification IN ('Genuine Deal', 'Good Deal')
        """
        params: List[Any] = []
        if category:
            query += " AND (p.category LIKE ? OR p.category_path LIKE ?)"
            params.extend([f"%{category}%", f"%{category}%"])
        if marketplace:
            query += " AND m.slug = ?"
            params.append(marketplace.lower())

        query += " ORDER BY pdr.deal_score DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = conn.execute(query, params).fetchall()
        return {
            "page": page,
            "limit": limit,
            "count": len(rows),
            "deals": [dict(r) for r in rows],
        }
    finally:
        conn.close()


@router.get("/deals/suspicious")
def get_suspicious_deals(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    category: Optional[str] = Query(None),
    marketplace: Optional[str] = Query(None),
):
    """Paginated suspicious deals flagged with misleading pricing patterns."""
    offset = (page - 1) * limit
    conn = db.get_conn()
    try:
        query = """
            SELECT pdr.deal_score, pdr.deal_classification, pdr.current_price,
                   pdr.current_mrp, pdr.median_price, pdr.advertised_discount_pct,
                   pdr.true_discount_vs_median_pct, pdr.trap_flags, pdr.confidence_level,
                   p.product_id, p.title, p.brand, p.category, p.image_url,
                   pp.product_url, m.slug as marketplace_slug, m.name as marketplace_name
            FROM price_detection_results pdr
            JOIN products p ON pdr.product_id = p.product_id
            JOIN product_prices pp ON pdr.product_price_id = pp.id
            JOIN marketplaces m ON pp.marketplace_id = m.id
            WHERE pdr.deal_classification = 'Potentially Misleading Discount'
        """
        params: List[Any] = []
        if category:
            query += " AND (p.category LIKE ? OR p.category_path LIKE ?)"
            params.extend([f"%{category}%", f"%{category}%"])
        if marketplace:
            query += " AND m.slug = ?"
            params.append(marketplace.lower())

        query += " ORDER BY pdr.deal_score ASC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = conn.execute(query, params).fetchall()
        deals = []
        for r in rows:
            d = dict(r)
            if isinstance(d.get("trap_flags"), str):
                try:
                    d["trap_flags"] = json.loads(d["trap_flags"])
                except Exception:
                    pass
            deals.append(d)

        return {
            "page": page,
            "limit": limit,
            "count": len(deals),
            "deals": deals,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Community Feedback Endpoints for Price Trap Machine Learning Loop
# ---------------------------------------------------------------------------

@router.post("/trap-feedback", response_model=TrapFeedbackResponse)
@router.post("/api/v1/trap-feedback", response_model=TrapFeedbackResponse)
def submit_trap_feedback(payload: TrapFeedbackRequest):
    """Community feedback loop: records votes on whether a flagged price trap is accurate."""
    if payload.feedback_type.lower() not in ("trap", "genuine", "not_interested"):
        raise HTTPException(status_code=400, detail="feedback_type must be 'trap', 'genuine', or 'not_interested'")
    res = db.record_trap_feedback(
        product_id=payload.product_id,
        feedback_type=payload.feedback_type,
        user_id=payload.user_id or "guest",
        comments=payload.comments,
    )
    return TrapFeedbackResponse(
        status="success",
        message="Thank you! Feedback recorded for price trap learning.",
        feedback=res,
    )


@router.get("/trap-feedback/{product_id}/summary", response_model=TrapFeedbackSummaryResponse)
@router.get("/api/v1/trap-feedback/{product_id}/summary", response_model=TrapFeedbackSummaryResponse)
def get_trap_feedback_summary(product_id: str):
    """Retrieve community accuracy ratio and vote counts for a price trap assessment."""
    summary = db.get_trap_feedback_summary(product_id)
    return TrapFeedbackSummaryResponse(**summary)

