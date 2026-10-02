"""
Deal Investigation Service.
Orchestrates URL validation, PDP extraction, concurrent cross-store search,
price history aggregation, MRP anomaly detection, Deal Score, and decision engine.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

from .. import db
from ..adapters.scrapers.amazon_in import AmazonInAdapter
from ..adapters.scrapers.croma import CromaAdapter
from ..adapters.scrapers.flipkart import FlipkartAdapter
from ..config import settings
from ..models import Availability, NormalizedOffer, NormalizedSpecs, RawOffer, utcnow
from ..normalize import normalize_offer_specs
from ..scoring import calculate_canonical_deal_score
from . import affiliate, circuit_breaker
from .decision_engine import evaluate_decision
from .discount_intel import analyze_discount_anomalies
from .price_intel import compute_price_intel
from .product_page import fetch_and_extract_pdp
from .url_resolver import ResolvedUrlResult, resolve_url

logger = logging.getLogger("dealfinder.investigation")

# Global reference holding background investigation tasks to prevent garbage collection
_BACKGROUND_TASKS: Set[asyncio.Task] = set()

# Rate limiting token bucket per IP (10 req/min)
_RATE_LIMIT_BUCKET: Dict[str, List[float]] = {}
RATE_LIMIT_BUCKETS = _RATE_LIMIT_BUCKET
_RATE_LIMIT_LOCK = asyncio.Lock()


async def check_rate_limit(client_ip: str) -> bool:
    """Returns True if within rate limit, False if exceeded."""
    limit = getattr(settings, "investigation_rate_limit_per_minute", 10)
    now = time.time()
    async with _RATE_LIMIT_LOCK:
        timestamps = _RATE_LIMIT_BUCKET.setdefault(client_ip, [])
        # Keep only timestamps in last 60 seconds
        cutoff = now - 60.0
        _RATE_LIMIT_BUCKET[client_ip] = [t for t in timestamps if t > cutoff]
        if len(_RATE_LIMIT_BUCKET[client_ip]) >= limit:
            return False
        _RATE_LIMIT_BUCKET[client_ip].append(now)
        return True


def _build_initial_stages() -> List[Dict[str, Any]]:
    return [
        {"name": "detected", "label": "Product link detected", "status": "running"},
        {"name": "product_page", "label": "Reading product page", "status": "pending"},
        {"name": "other_stores", "label": "Checking other stores", "status": "pending"},
        {"name": "history", "label": "Analyzing price history", "status": "pending"},
        {"name": "analysis", "label": "Computing Deal Score & Verdict", "status": "pending"},
    ]


def _update_stage_status(
    stages: List[Dict[str, Any]], stage_name: str, status: str, message: Optional[str] = None
) -> None:
    for s in stages:
        if s["name"] == stage_name:
            s["status"] = status
            if message:
                s["message"] = message
            break


def _build_cross_store_query(offer: NormalizedOffer, fallback_slug: Optional[str] = None) -> str:
    """
    Constructs search query for other stores:
    brand + model + strongest specs (storage/ram/gpu/screen), avoiding marketing fluff.
    """
    specs = offer.specs
    tokens: List[str] = []
    if specs.brand:
        tokens.append(specs.brand)
    if specs.model:
        tokens.append(specs.model)
    else:
        # If model is unknown, pick meaningful tokens from title
        clean = offer.source_title.replace("-", " ").replace("/", " ")
        words = clean.split()
        meaningful = [w for w in words if len(w) > 2 and w.lower() not in ("with", "and", "the", "for", "black", "blue", "white", "silver")]
        tokens.extend(meaningful[:6])

    if specs.storage and specs.storage.lower() not in " ".join(tokens).lower():
        tokens.append(specs.storage)
    if specs.ram and specs.ram.lower() not in " ".join(tokens).lower():
        tokens.append(specs.ram)
    if specs.gpu and specs.gpu.lower() not in " ".join(tokens).lower():
        tokens.append(specs.gpu)
    if specs.screen_size and specs.screen_size.lower() not in " ".join(tokens).lower():
        tokens.append(specs.screen_size)

    q = " ".join(tokens).strip()
    if len(q) < 5 and fallback_slug:
        return fallback_slug
    return q if q else (offer.source_title[:40])


def _derive_history_variant_key(offer: NormalizedOffer, native_id: Optional[str]) -> str:
    """
    Variant identity for history:
    If normalization yields a confident model (specs.model present), use specs.variant_key().
    Otherwise use native:{store_id}:{native_product_id} so unrelated products never collide.
    """
    if offer.specs and offer.specs.model:
        return offer.specs.variant_key()
    nid = native_id or offer.sku or "unknown"
    return f"native:{offer.store_id}:{nid}"


async def run_investigation_job(
    investigation_id: str,
    resolved: ResolvedUrlResult,
) -> None:
    """
    Main asynchronous background worker executing the investigation stages.
    """
    start_time = time.perf_counter()
    started_at_iso = datetime.now(timezone.utc).isoformat()
    stages = _build_initial_stages()

    # Stage 1: detected
    _update_stage_status(stages, "detected", "completed")
    _update_stage_status(stages, "product_page", "running")
    db.update_investigation(
        investigation_id,
        stage="product_page",
        stages_json=json.dumps(stages),
    )

    source_store = resolved.store_id
    canonical_url = resolved.canonical_url
    native_id = resolved.native_product_id
    slug_title = resolved.slug_title

    source_raw: Optional[RawOffer] = None
    pdp_status = "UNKNOWN"
    warnings: List[str] = []

    # Overall job deadline
    overall_deadline = getattr(settings, "investigation_overall_deadline_seconds", 25.0)
    pdp_budget = getattr(settings, "investigation_pdp_timeout_seconds", 12.0)
    store_budget = getattr(settings, "investigation_store_timeout_seconds", 12.0)

    # Stage 2: Fetch and Extract PDP
    try:
        source_raw, pdp_status = await asyncio.wait_for(
            fetch_and_extract_pdp(canonical_url, source_store, timeout=pdp_budget - 2.0),
            timeout=pdp_budget,
        )
    except asyncio.TimeoutError:
        pdp_status = "TIMEOUT"
        logger.warning("[INVESTIGATION] PDP timeout for %s", canonical_url)
    except Exception as e:
        pdp_status = "ERROR"
        logger.warning("[INVESTIGATION] PDP error for %s: %s", canonical_url, e)

    # Fallback chain 2: If PDP blocked/failed, search store adapter with slug title
    if not source_raw and source_store and native_id:
        try:
            logger.info("[INVESTIGATION] Attempting adapter fallback for %s native_id=%s", source_store, native_id)
            adapter_cls = {"amazon_in": AmazonInAdapter, "flipkart": FlipkartAdapter, "croma": CromaAdapter}.get(source_store)
            if adapter_cls:
                adapt = adapter_cls()
                q_term = slug_title or native_id
                s_res = await asyncio.wait_for(adapt.search(q_term), timeout=6.0)
                for off in s_res.offers:
                    if native_id.lower() in off.url.lower() or (off.sku and off.sku.lower() == native_id.lower()):
                        source_raw = off
                        pdp_status = "SUCCESS_VIA_SEARCH"
                        break
        except Exception as e:
            logger.debug("[INVESTIGATION] Fallback search failed: %s", e)

    # Establish source product offer and provenance
    source_provenance: Dict[str, str] = {}
    is_partial = False

    if source_raw:
        source_specs = normalize_offer_specs(source_raw)
        source_offer = NormalizedOffer(
            offer_id=f"{source_raw.store_id}:{source_raw.url}",
            store_id=source_raw.store_id,
            store_name=source_raw.store_name,
            url=source_raw.url,
            source_title=source_raw.source_title,
            price=source_raw.raw_price or 0.0,
            mrp=source_raw.mrp,
            final_price=source_raw.raw_price or 0.0,
            availability=source_raw.availability,
            seller_name=source_raw.seller_name,
            seller_rating=source_raw.seller_rating,
            product_rating=source_raw.product_rating,
            review_count=source_raw.review_count,
            specs=source_specs,
            sku=native_id or source_raw.sku,
            image_url=source_raw.image_url,
            extraction_method=source_raw.extraction_method,
            match_confidence=1.0,
            match_method="source_pdp",
            checked_at=utcnow(),
        )
        source_provenance = {
            "title": "OBSERVED",
            "price": "OBSERVED" if source_offer.final_price > 0 else "UNAVAILABLE",
            "mrp": "OBSERVED" if source_offer.mrp else "UNAVAILABLE",
            "rating": "OBSERVED" if source_offer.product_rating else "UNAVAILABLE",
        }
        _update_stage_status(stages, "product_page", "completed")
    else:
        # Fallback chain 3: Mark source as partial
        is_partial = True
        warnings.append(f"Could not load direct pricing from {resolved.store_name} ({pdp_status}). Showing comparative search.")
        synthetic_raw = RawOffer(
            store_id=source_store,
            store_name=resolved.store_name,
            source_title=slug_title or "Product Investigation",
            url=canonical_url,
            raw_price=0.0,
            mrp=None,
            availability=Availability.UNKNOWN,
        )
        source_specs = normalize_offer_specs(synthetic_raw)
        source_offer = NormalizedOffer(
            offer_id=f"{source_store}:{canonical_url}",
            store_id=source_store,
            store_name=resolved.store_name,
            url=canonical_url,
            source_title=slug_title or "Product Investigation",
            price=0.0,
            mrp=None,
            final_price=0.0,
            availability=Availability.UNKNOWN,
            specs=source_specs,
            sku=native_id,
            extraction_method=synthetic_raw.extraction_method,
            match_confidence=1.0,
            checked_at=utcnow(),
        )
        source_provenance = {
            "title": "ESTIMATED" if slug_title else "UNAVAILABLE",
            "price": "UNAVAILABLE",
            "mrp": "UNAVAILABLE",
            "rating": "UNAVAILABLE",
        }
        _update_stage_status(stages, "product_page", "unavailable", message=f"Source page {pdp_status.lower()}")

    # Determine history variant key
    variant_key = _derive_history_variant_key(source_offer, native_id)

    # Record current source observation if observed
    if source_offer.final_price > 0 and source_store:
        try:
            db.record_price_observation(
                variant_key=variant_key,
                store_id=source_store,
                price=source_offer.final_price,
                mrp=source_offer.mrp,
                observed_at=datetime.now(timezone.utc),
                availability=source_offer.availability.value,
                seller_name=source_offer.seller_name,
            )
        except Exception as e:
            logger.debug("[INVESTIGATION] Failed recording observation: %s", e)

    # Stage 3 & 4: Other Stores & History (Run concurrently)
    _update_stage_status(stages, "other_stores", "running")
    _update_stage_status(stages, "history", "running")
    db.update_investigation(
        investigation_id,
        stage="other_stores",
        stages_json=json.dumps(stages),
    )

    # 1. Start History Intel task
    async def _run_history():
        return compute_price_intel(
            variant_key=variant_key,
            store_id=source_store,
            current_price=source_offer.final_price if source_offer.final_price > 0 else None,
            current_mrp=source_offer.mrp,
        )

    history_task = asyncio.create_task(_run_history())

    # 2. Build Other Stores search tasks
    cross_query = _build_cross_store_query(source_offer, fallback_slug=slug_title)
    supported_adapters = [
        ("amazon_in", AmazonInAdapter),
        ("flipkart", FlipkartAdapter),
        ("croma", CromaAdapter),
    ]
    # Filter out source store
    other_adapters = [(s_id, cls) for s_id, cls in supported_adapters if s_id != source_store]

    from ..matching import classify_match

    async def _search_one_store(s_id: str, adapter_cls) -> Dict[str, Any]:
        store_display = {"amazon_in": "Amazon.in", "flipkart": "Flipkart", "croma": "Croma"}.get(s_id, s_id)
        if not circuit_breaker.is_adapter_available(s_id):
            return {
                "store_id": s_id,
                "store_name": store_display,
                "state": "UNAVAILABLE",
                "match_class": "NONE",
                "match_confidence": 0.0,
                "price": None,
                "mrp": None,
                "availability": "unknown",
                "url": "",
                "checked_at": utcnow().isoformat(),
                "reason": "Temporarily paused by circuit breaker",
            }

        adapt = adapter_cls()
        t0 = time.perf_counter()
        try:
            s_res = await asyncio.wait_for(adapt.search(cross_query), timeout=store_budget)
            circuit_breaker.record_adapter_result(s_id, status_or_success=s_res.status.value, latency_ms=(time.perf_counter() - t0) * 1000)
            if not s_res.offers:
                return {
                    "store_id": s_id,
                    "store_name": store_display,
                    "state": "NO_MATCH",
                    "match_class": "NONE",
                    "match_confidence": 0.0,
                    "price": None,
                    "mrp": None,
                    "availability": "unknown",
                    "url": "",
                    "checked_at": utcnow().isoformat(),
                    "reason": "No catalog match found for query",
                }

            # Filter candidates through classify_match
            scored_candidates: List[Tuple[str, float, NormalizedOffer, str]] = []
            for raw_c in s_res.offers:
                c_specs = normalize_offer_specs(raw_c)
                cand_offer = NormalizedOffer(
                    offer_id=f"{raw_c.store_id}:{raw_c.url}",
                    store_id=raw_c.store_id,
                    store_name=raw_c.store_name,
                    url=raw_c.url,
                    source_title=raw_c.source_title,
                    price=raw_c.raw_price or 0.0,
                    mrp=raw_c.mrp,
                    final_price=raw_c.raw_price or 0.0,
                    availability=raw_c.availability,
                    seller_name=raw_c.seller_name,
                    seller_rating=raw_c.seller_rating,
                    specs=c_specs,
                    sku=raw_c.sku,
                    image_url=raw_c.image_url,
                    extraction_method=raw_c.extraction_method,
                    checked_at=utcnow(),
                )
                m_class, m_conf, m_reason = classify_match(source_offer, cand_offer)
                if m_class in ("SAME", "SIMILAR"):
                    scored_candidates.append((m_class, m_conf, cand_offer, m_reason or ""))

            if not scored_candidates:
                return {
                    "store_id": s_id,
                    "store_name": store_display,
                    "state": "NO_MATCH",
                    "match_class": "NONE",
                    "match_confidence": 0.0,
                    "price": None,
                    "mrp": None,
                    "availability": "unknown",
                    "url": "",
                    "checked_at": utcnow().isoformat(),
                    "reason": "Candidates did not meet strict specification identity",
                }

            # Pick best candidate: SAME first, then in-stock, then lowest price
            def _sort_key(item):
                m_cls, m_cnf, off, _ = item
                is_same = 1 if m_cls == "SAME" else 0
                in_stock = 1 if off.availability == Availability.IN_STOCK else 0
                return (-is_same, -in_stock, off.final_price)

            scored_candidates.sort(key=_sort_key)
            best_m_class, best_m_conf, best_offer, best_reason = scored_candidates[0]

            aff_link, _ = affiliate.get_affiliate_url(s_id, best_offer.url)
            final_url = aff_link or best_offer.url

            # Record SAME match observation
            if best_m_class == "SAME" and best_offer.final_price > 0:
                try:
                    db.record_price_observation(
                        variant_key=variant_key,
                        store_id=s_id,
                        price=best_offer.final_price,
                        mrp=best_offer.mrp,
                        observed_at=datetime.now(timezone.utc),
                        availability=best_offer.availability.value,
                        seller_name=best_offer.seller_name,
                    )
                except Exception as e:
                    logger.debug("[INVESTIGATION] Failed recording SAME match observation: %s", e)

            return {
                "store_id": s_id,
                "store_name": store_display,
                "state": "AVAILABLE",
                "match_class": best_m_class,
                "match_confidence": round(best_m_conf, 2),
                "price": best_offer.final_price,
                "mrp": best_offer.mrp,
                "availability": best_offer.availability.value,
                "url": final_url,
                "checked_at": utcnow().isoformat(),
                "reason": f"Matched as {best_m_class} ({best_reason})",
            }
        except asyncio.TimeoutError:
            circuit_breaker.record_adapter_result(s_id, status_or_success="timeout", latency_ms=store_budget * 1000)
            return {
                "store_id": s_id,
                "store_name": store_display,
                "state": "TIMEOUT",
                "match_class": "NONE",
                "match_confidence": 0.0,
                "price": None,
                "mrp": None,
                "availability": "unknown",
                "url": "",
                "checked_at": utcnow().isoformat(),
                "reason": f"Store search timed out after {store_budget:.0f}s",
            }
        except Exception as e:
            circuit_breaker.record_adapter_result(s_id, status_or_success="network_error", latency_ms=1000)
            return {
                "store_id": s_id,
                "store_name": store_display,
                "state": "UNAVAILABLE",
                "match_class": "NONE",
                "match_confidence": 0.0,
                "price": None,
                "mrp": None,
                "availability": "unknown",
                "url": "",
                "checked_at": utcnow().isoformat(),
                "reason": f"Store request failed: {e}",
            }

    store_tasks = [_search_one_store(s_id, cls) for s_id, cls in other_adapters]

    # Gather other store searches and history
    store_results = await asyncio.gather(*store_tasks, return_exceptions=True)
    clean_stores: List[Dict[str, Any]] = []
    for r in store_results:
        if isinstance(r, dict):
            clean_stores.append(r)
        else:
            clean_stores.append({
                "store_id": "unknown",
                "store_name": "Store",
                "state": "UNAVAILABLE",
                "match_class": "NONE",
                "match_confidence": 0.0,
                "price": None,
                "mrp": None,
                "availability": "unknown",
                "url": "",
                "checked_at": utcnow().isoformat(),
                "reason": "Store request failed unexpectedly",
            })

    _update_stage_status(stages, "other_stores", "completed")

    history_intel = await history_task
    _update_stage_status(stages, "history", "completed")

    # Stage 5: Analysis (MRP findings, Deal Score, Decision Engine)
    _update_stage_status(stages, "analysis", "running")
    db.update_investigation(
        investigation_id,
        stage="analysis",
        stages_json=json.dumps(stages),
    )

    # 1. Discount Anomaly findings
    mrp_findings = analyze_discount_anomalies(
        current_price=source_offer.final_price,
        current_mrp=source_offer.mrp,
        store_daily_series=history_intel.get("daily_series", []),
        history_windows=history_intel.get("windows"),
        store_name=resolved.store_name,
    )

    # 2. Canonical Deal Score
    same_stores = [s for s in clean_stores if s.get("match_class") == "SAME"]
    competitor_prices = [float(s["price"]) for s in same_stores if s.get("price") is not None and s.get("price") > 0]

    canonical_score_data = calculate_canonical_deal_score(
        offer=source_offer,
        history=None,  # Will read via windows/intel
        competitor_prices=competitor_prices,
        mrp_findings=mrp_findings,
    )

    # 3. Decision Engine Verdict
    verdict_data = evaluate_decision(
        current_price=source_offer.final_price if source_offer.final_price > 0 else None,
        current_mrp=source_offer.mrp,
        availability=source_offer.availability,
        deal_score=canonical_score_data["total"],
        history_windows=history_intel.get("windows", {}),
        history_scope=history_intel.get("scope", "none"),
        mrp_findings=mrp_findings,
        other_same_offers=same_stores,
        product_rating=source_offer.product_rating,
        review_count=source_offer.review_count,
    )

    _update_stage_status(stages, "analysis", "completed")

    # Final result schema
    duration_ms = int((time.perf_counter() - start_time) * 1000)
    final_status = "partial" if (is_partial or any(s["state"] in ("TIMEOUT", "BLOCKED") for s in clean_stores)) else "completed"

    aff_source, _ = affiliate.get_affiliate_url(source_store, source_offer.url)
    source_url_final = aff_source or source_offer.url

    result = {
        "product": {
            "title": source_offer.source_title,
            "brand": source_offer.specs.brand,
            "native_id": native_id,
            "store_id": source_store,
            "store_name": resolved.store_name,
            "url": source_url_final,
            "image_url": source_offer.image_url,
            "price": source_offer.final_price if source_offer.final_price > 0 else None,
            "mrp": source_offer.mrp,
            "displayed_discount_pct": round(((source_offer.mrp - source_offer.final_price) / source_offer.mrp) * 100, 1) if (source_offer.mrp and source_offer.final_price > 0 and source_offer.mrp > source_offer.final_price) else 0.0,
            "availability": source_offer.availability.value,
            "seller_name": source_offer.seller_name,
            "seller_rating": source_offer.seller_rating,
            "product_rating": source_offer.product_rating,
            "review_count": source_offer.review_count,
            "key_specs": {
                k: getattr(source_offer.specs, k)
                for k in ("storage", "ram", "color", "gpu", "screen_size", "cpu")
                if getattr(source_offer.specs, k, None)
            },
            "checked_at": utcnow().isoformat(),
            "provenance": source_provenance,
        },
        "stores": clean_stores,
        "history": history_intel,
        "mrp_findings": mrp_findings,
        "score": canonical_score_data,
        "verdict": verdict_data,
        "meta": {
            "started_at": started_at_iso,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "duration_ms": duration_ms,
            "served_from_cache": False,
            "stale": False,
            "warnings": warnings,
        },
    }

    # Persist completed result
    db.update_investigation(
        investigation_id,
        status=final_status,
        stage="completed",
        stages_json=json.dumps(stages),
        result_json=json.dumps(result),
        finished=True,
    )


async def start_investigation(
    raw_url: str,
    client_ip: str = "127.0.0.1",
) -> Tuple[int, Dict[str, Any]]:
    """
    HTTP entrypoint logic:
    - Rate limit check (429)
    - URL validation & canonicalization (400)
    - In-flight deduplication / Cache check (200)
    - Job scheduling (202)
    """
    if not getattr(settings, "investigation_enabled", True):
        return 503, {"error_code": "investigation_disabled", "message": "Deal investigation service is temporarily disabled."}

    # Rate limiting
    if not await check_rate_limit(client_ip):
        return 429, {"error_code": "rate_limited", "message": "Too many requests. Please wait a minute before starting another investigation."}

    resolved = await resolve_url(raw_url)
    if not resolved.is_valid:
        return 400, {
            "error_code": resolved.error_code or "invalid_url",
            "message": resolved.error_message or "Invalid product URL provided.",
            "store_id": resolved.store_id,
            "store_name": resolved.store_name,
        }

    canonical_url = resolved.canonical_url

    # Check for in-flight running job on same canonical URL (idempotent dedupe)
    existing_row = db.get_investigation_by_canonical_url(canonical_url)
    now_dt = datetime.now(timezone.utc)

    if existing_row:
        if existing_row["status"] == "running":
            # In-flight deduplication
            return 202, {
                "investigation_id": existing_row["id"],
                "status": "running",
                "canonical_url": canonical_url,
                "store_id": existing_row["store_id"],
                "served_from_cache": False,
            }

        if existing_row["status"] in ("completed", "partial") and existing_row.get("result_json"):
            created_at_dt = datetime.fromisoformat(existing_row["created_at"])
            age = now_dt - created_at_dt
            ttl_minutes = getattr(settings, "investigation_cache_ttl_minutes", 30)

            # Fresh cache hit
            if age <= timedelta(minutes=ttl_minutes):
                res_obj = json.loads(existing_row["result_json"])
                meta = res_obj.setdefault("meta", {})
                meta["served_from_cache"] = True
                meta["data_age_seconds"] = int(age.total_seconds())
                return 200, {
                    "investigation_id": existing_row["id"],
                    "status": existing_row["status"],
                    "canonical_url": canonical_url,
                    "store_id": existing_row["store_id"],
                    "served_from_cache": True,
                    "meta": meta,
                    "result": res_obj,
                }

            # Stale-while-revalidate (between TTL and 6 hours)
            if age <= timedelta(hours=6):
                res_obj = json.loads(existing_row["result_json"])
                meta = res_obj.setdefault("meta", {})
                meta["served_from_cache"] = True
                meta["stale"] = True
                meta["data_age_seconds"] = int(age.total_seconds())

                # Trigger background refresh
                new_inv_id = db.create_investigation(canonical_url=canonical_url, store_id=resolved.store_id)
                t = asyncio.create_task(run_investigation_job(new_inv_id, resolved))
                _BACKGROUND_TASKS.add(t)
                t.add_done_callback(_BACKGROUND_TASKS.discard)

                return 200, {
                    "investigation_id": existing_row["id"],
                    "status": existing_row["status"],
                    "canonical_url": canonical_url,
                    "store_id": existing_row["store_id"],
                    "served_from_cache": True,
                    "stale": True,
                    "meta": meta,
                    "result": res_obj,
                }

    # Create new investigation row and launch task
    inv_id = db.create_investigation(
        canonical_url=canonical_url,
        store_id=resolved.store_id,
        stages_json=json.dumps(_build_initial_stages()),
    )

    task = asyncio.create_task(run_investigation_job(inv_id, resolved))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)

    return 202, {
        "investigation_id": inv_id,
        "status": "running",
        "canonical_url": canonical_url,
        "store_id": resolved.store_id,
    }


def get_investigation_status(investigation_id: str) -> Tuple[int, Dict[str, Any]]:
    """Single DB read polling endpoint."""
    if not getattr(settings, "investigation_enabled", True):
        return 503, {"error_code": "investigation_disabled", "message": "Deal investigation service is temporarily disabled."}

    row = db.get_investigation(investigation_id)
    if not row:
        return 404, {"error_code": "not_found", "message": "Investigation not found."}

    stages = json.loads(row["stages_json"]) if row.get("stages_json") else []
    result = json.loads(row["result_json"]) if row.get("result_json") else None

    return 200, {
        "investigation_id": row["id"],
        "canonical_url": row["canonical_url"],
        "store_id": row["store_id"],
        "status": row["status"],
        "stage": row["stage"],
        "stages": stages,
        "result": result,
        "error": row.get("error"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "finished_at": row.get("finished_at"),
    }
