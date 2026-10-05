"""
Search Job Manager: Handles asynchronous background search jobs and streaming SSE
delivery of incremental retailer results, instant local catalog matches, and state tracking.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Dict, List, Optional, Set

from ..adapters.base import BaseStoreAdapter
from ..models import (
    NormalizedOffer,
    ScoredOffer,
    ScrapeResult,
    SearchResponse,
    StoreStatus,
    UnifiedProductItem,
    VariantResult,
)
from ..normalize import is_valid_product_url, normalize_offer_specs
from ..orchestrator import (
    _apply_intent_filters,
    _build_unified_products,
    _build_warnings,
    _cache_key,
    _history_points_for_group,
    _pick_best_offer,
    _prepare_batch_persistence_data,
    real_adapters,
)
from ..matching import canonical_title, group_offers_into_variants
from ..pricing import compute_history_stats
from ..query_parser import parse_query
from ..scoring import compute_confidence, compute_deal_score, detect_fake_discount
from ..empirical_scorer import PriceObservation
from ..services import circuit_breaker
from ..config import settings
from .. import db
from .cache import search_lru_cache
from .intent import QueryIntent, classify_intent
from .intent_parser import parse_shopping_query
from .strategies import get_strategy_for_category

logger = logging.getLogger("dealfinder.search.jobs")

STORE_NAMES: Dict[str, str] = {
    "amazon_in": "Amazon",
    "flipkart": "Flipkart",
    "myntra": "Myntra",
    "ajio": "AJIO",
    "meesho": "Meesho",
    "croma": "Croma",
    "reliance_digital": "Reliance Digital",
    "tatacliq": "Tata CLiQ",
    "snapdeal": "Snapdeal",
    "desidime_feed": "DesiDime",
    "duckduckgo": "Web search",
}


@dataclass
class SearchJob:
    job_id: str
    query: str
    status: str = "pending"  # "pending" | "streaming" | "completed" | "failed" | "cancelled"
    created_at: float = field(default_factory=time.time)
    total_stores: int = 0
    completed_stores: List[str] = field(default_factory=list)
    failed_stores: List[str] = field(default_factory=list)
    products: List[dict] = field(default_factory=list)
    results: List[VariantResult] = field(default_factory=list)
    error: Optional[str] = None
    warnings: List[str] = field(default_factory=list)


class SearchJobManager:
    """
    Manages interactive search jobs and streaming generator for Server-Sent Events.
    """

    def __init__(self) -> None:
        self.jobs: Dict[str, SearchJob] = {}
        self._max_jobs: int = 200

    def _cleanup_old_jobs(self) -> None:
        now = time.time()
        if len(self.jobs) > self._max_jobs:
            expired = [jid for jid, j in self.jobs.items() if now - j.created_at > 3600]
            for jid in expired:
                self.jobs.pop(jid, None)
            if len(self.jobs) > self._max_jobs:
                oldest = sorted(self.jobs.keys(), key=lambda k: self.jobs[k].created_at)
                for jid in oldest[: len(self.jobs) - self._max_jobs]:
                    self.jobs.pop(jid, None)

    def get_job(self, job_id: str) -> Optional[SearchJob]:
        return self.jobs.get(job_id)

    async def stream_search(
        self,
        query: str,
        category: Optional[str] = None,
        subcategory: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        brand: Optional[str] = None,
        min_deal_score: Optional[float] = None,
        sort_by: str = "deal_score_desc",
        use_cache: bool = True,
        request: Optional[Any] = None,
        per_store_timeout: Optional[float] = None,
    ) -> AsyncGenerator[str, None]:
        """
        Stream search progress and incremental results via SSE (text/event-stream).
        """
        self._cleanup_old_jobs()
        job_id = hashlib.sha256(f"{query}:{time.time()}".encode()).hexdigest()[:16]
        search_id = f"search_{int(time.time() * 1000)}_{job_id}"
        job = SearchJob(job_id=job_id, query=query, status="streaming")
        self.jobs[job_id] = job

        logger.info("[SEARCH START search_id=%s query='%s']", search_id, query)

        # 1. Fast deterministic intent extraction (< 0.5ms)
        pq = parse_query(query)
        cache_key = pq.canonical_cache_key()

        # Check 15-Minute Cache First with Canonical Key
        if use_cache:
            from datetime import timedelta
            db_cached = db.cache_get(cache_key, timedelta(minutes=15))
            if db_cached:
                try:
                    cached_resp = SearchResponse.model_validate_json(db_cached)
                    prods = [p.model_dump() for p in (cached_resp.products or [])]
                    job.status = "completed"
                    job.products = prods
                    logger.info("[JobManager] Cache hit search_id=%s for '%s' (%d products)", search_id, query, len(prods))
                    yield f"event: cached_results\ndata: {json.dumps({'job_id': job_id, 'search_id': search_id, 'status': 'completed', 'cached': True, 'total_matches': len(prods), 'stores_compared': cached_resp.stores_compared, 'products': prods, 'warnings': cached_resp.warnings})}\n\n"
                    await asyncio.sleep(0)
                    yield f"event: complete\ndata: {json.dumps({'job_id': job_id, 'search_id': search_id, 'status': 'completed', 'cached': True, 'total_matches': len(prods), 'stores_compared': cached_resp.stores_compared, 'products': prods, 'warnings': cached_resp.warnings})}\n\n"
                    await asyncio.sleep(0)
                    return
                except Exception:
                    pass

        # 2. IMMEDIATE EMISSION: Instant local catalog deals (< 15ms)
        try:
            local_rows = await asyncio.to_thread(db.search_local_catalog_deals, query, 15)
            initial_deals = []
            for r in local_rows:
                disc = r["displayed_discount_pct"] or 0.0
                pid = hashlib.sha256(f"{r['store_id']}:{r['url']}".encode()).hexdigest()[:16]
                initial_deals.append({
                    "product_id": pid,
                    "title": r["product_title"],
                    "canonical_title": r["product_title"],
                    "brand": r["brand"],
                    "price": r["current_price"],
                    "current_price": r["current_price"],
                    "mrp": r["mrp"],
                    "store": r["store_name"],
                    "store_name": r["store_name"],
                    "store_url": r["url"],
                    "url": r["url"],
                    "deal_score": r["deal_score"],
                    "recommendation": r["recommendation"],
                    "confidence_level": r["confidence_level"],
                    "displayed_discount_pct": disc,
                    "verified_discount_pct": r["verified_discount_pct"],
                    "image": r["image_url"],
                    "image_url": r["image_url"],
                    "variant_key": r["variant_key"],
                    "source": r["store_id"],
                })

            yield f"event: initial\ndata: {json.dumps({'job_id': job_id, 'search_id': search_id, 'status': 'searching', 'instant_catalog_matches': initial_deals, 'count': len(initial_deals)})}\n\n"
            await asyncio.sleep(0)
        except Exception as exc:
            logger.warning("[JobManager] Failed to fetch local catalog deals: %s", exc)
            yield f"event: initial\ndata: {json.dumps({'job_id': job_id, 'search_id': search_id, 'status': 'searching', 'instant_catalog_matches': [], 'count': 0})}\n\n"
            await asyncio.sleep(0)

        # 3. Intent & Strategy Routing
        if max_price is None and pq.max_price is not None:
            max_price = pq.max_price
        if min_price is None and pq.min_price is not None:
            min_price = pq.min_price

        intent: QueryIntent = classify_intent(
            query_str=query,
            category_override=category or (str(pq.category) if pq.category else None),
            subcategory_override=subcategory or pq.subcategory,
        )
        if min_price is not None:
            intent.min_price = min_price
        if max_price is not None:
            intent.max_price = max_price
        if brand:
            intent.brand = brand
        elif pq.brand:
            intent.brand = pq.brand

        if pq.required_specs:
            intent.detected_specs.update(pq.required_specs)
        if pq.gender:
            setattr(intent, "gender", pq.gender)
        if pq.age_min is not None:
            setattr(intent, "age_min", pq.age_min)
        if pq.age_max is not None:
            setattr(intent, "age_max", pq.age_max)
        if pq.requested_product_type:
            setattr(intent, "requested_product_type", pq.requested_product_type)
        if pq.fit:
            setattr(intent, "fit", pq.fit)
        if pq.style:
            setattr(intent, "style", pq.style)
        if pq.color:
            setattr(intent, "color", pq.color)
        if pq.fashion_attributes:
            setattr(intent, "fashion_attributes", pq.fashion_attributes)
        if pq.category == "fashion" and not category:
            intent.primary_category = "fashion"

        primary_cat = intent.primary_category or (str(pq.category) if pq.category else None) or "electronics"
        strategy = get_strategy_for_category(primary_cat)
        all_adapters = real_adapters()
        targeted_adapters = strategy.filter_adapters(all_adapters)
        job.total_stores = len(targeted_adapters)
        targeted_store_ids = {a.store_id for a in targeted_adapters}

        # Inform client about targeted stores and mark omitted stores
        yield f"event: targeted_stores\ndata: {json.dumps({'job_id': job_id, 'search_id': search_id, 'targeted_stores': [STORE_NAMES.get(a.store_id, a.store_name) for a in targeted_adapters], 'category': primary_cat})}\n\n"
        await asyncio.sleep(0)

        # Emit parsed intent immediately so UI renders query understanding pills instantly
        yield f"event: intent\ndata: {json.dumps({'job_id': job_id, 'search_id': search_id, 'intent': pq.model_dump()})}\n\n"
        await asyncio.sleep(0)

        for s_id, s_name in STORE_NAMES.items():
            if s_id not in targeted_store_ids:
                yield f"event: status\ndata: {json.dumps({'job_id': job_id, 'search_id': search_id, 'store_id': s_id, 'store_name': s_name, 'status': 'n/a', 'raw_status': 'omitted', 'duration_ms': 0, 'completed_stores': 0, 'total_stores': len(targeted_adapters)})}\n\n"
        await asyncio.sleep(0)

        # Singular query generation for tech stores
        if primary_cat in ("mobiles", "smartphones", "laptops", "tablets", "smartwatches", "audio") and pq.generated_store_queries:
            clean_search_query = pq.generated_store_queries[0]
        else:
            clean_search_query = pq.clean_query or (pq.generated_store_queries[0] if pq.generated_store_queries else query)

        logger.info("[SEARCH INTENT search_id=%s category=%s clean='%s']", search_id, primary_cat, clean_search_query)

        # 4. Asynchronous incremental execution across adapters with bounded concurrency & deadlines
        scraper_timeout = per_store_timeout if per_store_timeout is not None else getattr(settings, "interactive_scraper_timeout_seconds", 8.0)
        GLOBAL_SEARCH_DEADLINE_SECONDS = getattr(settings, "global_search_deadline_seconds", 12.0)
        deadline = time.monotonic() + GLOBAL_SEARCH_DEADLINE_SECONDS

        adapter_semaphore = asyncio.Semaphore(6)

        async def _safe_adapter_search(a: BaseStoreAdapter) -> tuple[ScrapeResult, float]:
            async with adapter_semaphore:
                t0 = time.perf_counter()
                try:
                    res = await asyncio.wait_for(a.search(clean_search_query), timeout=scraper_timeout)
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    circuit_breaker.record_adapter_result(a.store_id, status_or_success=res.status.value, latency_ms=elapsed)
                    logger.info("[SCRAPER TELEMETRY search_id=%s] store=%s duration_ms=%.1f status=%s offers=%d", search_id, a.store_name, elapsed, res.status.value, len(res.offers))
                    return res, elapsed
                except asyncio.TimeoutError:
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    circuit_breaker.record_adapter_result(a.store_id, status_or_success="timeout", latency_ms=elapsed)
                    logger.warning("[SCRAPER TELEMETRY search_id=%s] store=%s duration_ms=%.1f status=timeout", search_id, a.store_name, elapsed)
                    return ScrapeResult(store_id=a.store_id, status=StoreStatus.TIMEOUT, offers=[]), elapsed
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    circuit_breaker.record_adapter_result(a.store_id, status_or_success="network_error", latency_ms=elapsed)
                    logger.warning("[SCRAPER TELEMETRY search_id=%s] store=%s duration_ms=%.1f status=network_error error=%s", search_id, a.store_name, elapsed, exc)
                    return ScrapeResult(store_id=a.store_id, status=StoreStatus.NETWORK_ERROR, offers=[]), elapsed

        accumulated_offers: List[NormalizedOffer] = []
        all_scrape_results: List[ScrapeResult] = []
        completed_count = 0
        total_stores = len(targeted_adapters)
        parsed_query_intent = pq

        active_tasks: List[asyncio.Task] = []

        async def _run_adapter_stage(stage_adapters: List[BaseStoreAdapter]):
            nonlocal completed_count
            stage_tasks = {
                asyncio.create_task(_safe_adapter_search(a)): a
                for a in stage_adapters
            }
            active_tasks.extend(stage_tasks.keys())
            pending_stage = set(stage_tasks.keys())

            while pending_stage:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.warning("[JobManager] Global search deadline (15.0s) reached. Cancelling %d pending scrapers.", len(pending_stage))
                    for pt in list(pending_stage):
                        pt.cancel()
                        a = stage_tasks[pt]
                        store_lbl = STORE_NAMES.get(a.store_id, a.store_name)
                        yield f"event: status\ndata: {json.dumps({'job_id': job_id, 'store_id': a.store_id, 'store_name': store_lbl, 'status': 'timeout', 'raw_status': 'global_timeout', 'duration_ms': round(GLOBAL_SEARCH_DEADLINE_SECONDS * 1000, 1), 'completed_stores': completed_count, 'total_stores': total_stores})}\n\n"
                    break

                if request and hasattr(request, "is_disconnected"):
                    if await request.is_disconnected():
                        logger.info("[JobManager] Client disconnected for query '%s'. Aborting pending tasks.", query)
                        for pt in pending_stage:
                            pt.cancel()
                        job.status = "cancelled"
                        return

                done, pending_stage = await asyncio.wait(
                    pending_stage,
                    timeout=min(max(remaining, 0.05), 0.5),
                    return_when=asyncio.FIRST_COMPLETED,
                )

                for fut in done:
                    a = stage_tasks[fut]
                    try:
                        result, elapsed = await fut
                    except asyncio.CancelledError:
                        continue
                    except Exception as exc:
                        logger.warning("[JobManager] Scraper error for %s: %s", a.store_name, exc)
                        result = ScrapeResult(store_id=a.store_id, status=StoreStatus.NETWORK_ERROR, offers=[])
                        elapsed = 0.0

                    all_scrape_results.append(result)
                    completed_count += 1

                    # Normalize newly arrived offers
                    new_norm_offers: List[NormalizedOffer] = []
                    for raw in result.offers:
                        specs = normalize_offer_specs(raw, hint_brand=parsed_query_intent.brand)
                        price = raw.raw_price or 0.0
                        final_price = price + (raw.shipping_cost or 0.0)
                        new_norm_offers.append(
                            NormalizedOffer(
                                offer_id=f"{raw.store_id}:{raw.url}",
                                store_id=raw.store_id,
                                store_name=raw.store_name,
                                url=raw.url,
                                source_title=raw.source_title,
                                price=price,
                                mrp=raw.mrp,
                                currency=raw.currency,
                                shipping_cost=raw.shipping_cost,
                                final_price=final_price,
                                availability=raw.availability,
                                seller_name=raw.seller_name,
                                seller_rating=raw.seller_rating,
                                specs=specs,
                                gtin_ean=raw.gtin_ean,
                                sku=raw.sku,
                                image_url=raw.image_url,
                                extraction_method=raw.extraction_method,
                                checked_at=raw.checked_at,
                            )
                        )

                    valid_new = [
                        o for o in new_norm_offers
                        if is_valid_product_url(o.url) and o.final_price > 0
                    ]
                    filtered_new = _apply_intent_filters(valid_new, parsed_query_intent)
                    accumulated_offers.extend(filtered_new)

                    store_label = STORE_NAMES.get(result.store_id, result.store_id)
                    status_val = "done" if result.status in (StoreStatus.SUCCESS, StoreStatus.NO_RESULTS) else ("timeout" if result.status == StoreStatus.TIMEOUT else "error")

                    if result.status in (StoreStatus.SUCCESS, StoreStatus.NO_RESULTS):
                        job.completed_stores.append(result.store_id)
                    else:
                        job.failed_stores.append(result.store_id)

                    yield f"event: status\ndata: {json.dumps({'job_id': job_id, 'store_id': result.store_id, 'store_name': store_label, 'status': status_val, 'raw_status': result.status.value, 'duration_ms': round(elapsed, 1), 'completed_stores': completed_count, 'total_stores': total_stores})}\n\n"
                    await asyncio.sleep(0)

                    incremental_products: List[dict] = []
                    if filtered_new:
                        for off in filtered_new:
                            disc = round(((off.mrp - off.final_price) / off.mrp) * 100, 1) if (off.mrp and off.mrp > off.final_price) else 0.0
                            pid = hashlib.sha256(f"{off.store_id}:{off.url}".encode()).hexdigest()[:16]
                            incremental_products.append({
                                "product_id": pid,
                                "variant_key": off.specs.variant_key(),
                                "title": off.source_title,
                                "canonical_title": off.source_title,
                                "price": off.final_price,
                                "current_price": off.final_price,
                                "mrp": off.mrp,
                                "displayed_discount_pct": disc,
                                "store": STORE_NAMES.get(off.store_id, off.store_name),
                                "store_name": STORE_NAMES.get(off.store_id, off.store_name),
                                "store_id": off.store_id,
                                "url": off.url,
                                "image": off.image_url,
                                "image_url": off.image_url,
                                "deal_score": 80.0 if disc >= 20 else (70.0 if disc > 0 else 60.0),
                                "recommendation": "BUY NOW" if disc >= 20 else "FAIR PRICE",
                                "confidence_level": "HIGH",
                            })

                    yield f"event: store_update\ndata: {json.dumps({'job_id': job_id, 'store_id': result.store_id, 'store_name': store_label, 'status': result.status.value, 'duration_ms': round(elapsed, 1), 'offers_found': len(filtered_new), 'completed_stores': completed_count, 'total_stores': total_stores, 'new_products': incremental_products})}\n\n"
                    await asyncio.sleep(0)

        try:
            if strategy.has_staged_search():
                tier_1_adapters = strategy.get_tier_adapters(all_adapters, 1)
                tier_2_adapters = strategy.get_tier_adapters(all_adapters, 2)
                total_stores = len(tier_1_adapters) + len(tier_2_adapters)
                job.total_stores = total_stores

                async for event_str in _run_adapter_stage(tier_1_adapters):
                    yield event_str

                # Check if Stage 1 yields sufficient results
                from types import SimpleNamespace
                prov_groups = group_offers_into_variants(accumulated_offers)
                prov_variants = [
                    SimpleNamespace(
                        variant_key=g[0].specs.variant_key(),
                        canonical_title=canonical_title(g[0].specs, g[0].source_title),
                        specs=g[0].specs,
                        best_offer=SimpleNamespace(offer=g[0]),
                        all_offers=[SimpleNamespace(offer=o) for o in g],
                    )
                    for g in prov_groups
                ]

                if strategy.is_tier_1_sufficient(prov_variants, intent):
                    logger.info("[JobManager] Stage 1 produced %d quality results for '%s'. Early terminating Stage 2.", len(prov_variants), query)
                    for a in tier_2_adapters:
                        store_lbl = STORE_NAMES.get(a.store_id, a.store_name)
                        yield f"event: status\ndata: {json.dumps({'job_id': job_id, 'store_id': a.store_id, 'store_name': store_lbl, 'status': 'done', 'raw_status': 'skipped_sufficient_tier_1', 'duration_ms': 0, 'completed_stores': completed_count, 'total_stores': total_stores})}\n\n"
                        await asyncio.sleep(0)
                else:
                    if deadline - time.monotonic() > 1.0:
                        async for event_str in _run_adapter_stage(tier_2_adapters):
                            yield event_str
                    else:
                        for a in tier_2_adapters:
                            store_lbl = STORE_NAMES.get(a.store_id, a.store_name)
                            yield f"event: status\ndata: {json.dumps({'job_id': job_id, 'store_id': a.store_id, 'store_name': store_lbl, 'status': 'timeout', 'raw_status': 'deadline_reached', 'duration_ms': 0, 'completed_stores': completed_count, 'total_stores': total_stores})}\n\n"
                            await asyncio.sleep(0)
            else:
                async for event_str in _run_adapter_stage(targeted_adapters):
                    yield event_str

        except asyncio.CancelledError:
            for t in active_tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*active_tasks, return_exceptions=True)
            job.status = "failed"
            job.error = "Cancelled"
            raise

        # 5. Final Reconciliation & Scoring across all accumulated stores
        all_groups = group_offers_into_variants(accumulated_offers)
        final_variants: List[VariantResult] = []
        all_obs: List[tuple] = []

        for group in all_groups:
            vkey = group[0].specs.variant_key()
            h_pts = _history_points_for_group(vkey, group)
            h_stats = compute_history_stats(h_pts)
            obs = [PriceObservation(price=p.price, mrp=p.mrp, store_id="history", observed_at=p.observed_at) for p in h_pts]
            for o in group:
                obs.append(PriceObservation(price=o.final_price, mrp=o.mrp, store_id=o.store_id, observed_at=o.checked_at))

            from ..models import Availability
            in_stock_comps = [o.final_price for o in group if o.availability == Availability.IN_STOCK]

            scored_offers = []
            for offer in group:
                avail_val = offer.availability.value if hasattr(offer.availability, "value") else str(offer.availability)
                iso_ts = offer.checked_at.isoformat() if hasattr(offer.checked_at, "isoformat") else str(offer.checked_at)
                all_obs.append((vkey, offer.store_id, offer.final_price, offer.mrp, iso_ts, vkey, iso_ts, avail_val, offer.seller_name))
                conf = compute_confidence(offer)
                f_flag = detect_fake_discount(offer.final_price, offer.mrp, h_stats)
                comps = [p for p in in_stock_comps if p != offer.final_price] or in_stock_comps
                s_out = compute_deal_score(offer, h_stats, conf, competitor_prices=comps, observations=obs)
                emp = getattr(s_out, "empirical", None)
                scored_offers.append(
                    ScoredOffer(
                        offer=offer,
                        history=h_stats,
                        fake_discount=f_flag,
                        confidence=conf,
                        deal_score=s_out.score,
                        verdict=s_out.verdict,
                        explanation=s_out.explanation,
                        recommendation=emp.recommendation.value if emp else None,
                        confidence_level=emp.confidence.value if emp else None,
                        confidence_score=emp.confidence_score if emp else None,
                        subscores=emp.subscores.model_dump() if emp else None,
                        evidence=emp.evidence.model_dump() if emp else None,
                        summary_rationale=emp.summary_rationale if emp else None,
                        empirical_deal_score=emp.deal_score if emp else None,
                    )
                )

            best = _pick_best_offer(scored_offers)
            final_variants.append(
                VariantResult(
                    variant_key=vkey,
                    canonical_title=canonical_title(group[0].specs, group[0].source_title),
                    specs=group[0].specs,
                    image_url=next((o.offer.image_url for o in scored_offers if o.offer.image_url), None),
                    best_offer=best,
                    all_offers=sorted(scored_offers, key=lambda so: so.offer.final_price),
                    total_offers=len(scored_offers),
                    sources_checked=total_stores,
                )
            )

        # Apply category ranking strategy
        final_variants = strategy.rank_results(final_variants, intent)

        # Batch persist to DB in background worker thread
        batch_obs, batch_prods, batch_offs = _prepare_batch_persistence_data(final_variants, all_obs, parsed_query_intent)
        if batch_obs or batch_prods or batch_offs:
            asyncio.create_task(asyncio.to_thread(db.batch_persist_search_results, batch_obs, batch_prods, batch_offs))

        # Build final unified products
        final_products = _build_unified_products(final_variants)
        prods_dump = [p.model_dump() for p in final_products]
        job.status = "completed"
        job.products = prods_dump
        job.results = final_variants

        # Cache response
        resp = SearchResponse(
            query=query,
            status="success" if final_variants else "no_results",
            search_time_ms=0,
            stores_compared=completed_count,
            best_price=min([p.price for p in final_products], default=None),
            products=final_products,
            parsed_intent=parsed_query_intent,
            sources_checked=total_stores,
            sources_successful=sum(1 for r in all_scrape_results if r.status in (StoreStatus.SUCCESS, StoreStatus.NO_RESULTS)),
            total_matches=len(final_variants),
            results=final_variants,
            warnings=_build_warnings(parsed_query_intent, final_variants, completed_count, total_stores, all_scrape_results),
        )
        try:
            await search_lru_cache.set(cache_key, resp, ttl_seconds=900)
            db.cache_set(cache_key, resp.model_dump_json())
        except Exception:
            pass

        # 6. Yield Final Complete Event
        yield f"event: complete\ndata: {json.dumps({'job_id': job_id, 'status': 'completed', 'total_matches': len(final_products), 'stores_compared': completed_count, 'products': prods_dump, 'parsed_intent': pq.model_dump(), 'warnings': resp.warnings})}\n\n"
        await asyncio.sleep(0)


search_job_manager = SearchJobManager()
