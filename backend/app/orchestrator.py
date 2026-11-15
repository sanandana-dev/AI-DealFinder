"""
The actual SEARCH -> COMPARE -> VERIFY -> RANK -> BEST DEAL pipeline.

Design intent: every stage is isolated so one store failing, one offer
having bad data, or one variant having no history never breaks the rest of
the response. Ranking always puts correctness ahead of raw price, per the
product spec: exact relevance > correct variant > reliable price >
availability > deal quality > freshness.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
import re

logger = logging.getLogger("dealfinder.orchestrator")
from .services.circuit_breaker_manager import circuit_breaker_manager
from .services.price_intelligence import format_freshness_and_status

_background_tasks: set[asyncio.Task] = set()

from . import db
from .config import settings
from .adapters.base import BaseStoreAdapter
from .matching import canonical_title, group_offers_into_variants
from .normalize import is_valid_product_url
from .models import (
    NormalizedOffer,
    NormalizedSpecs,
    ParsedIntent,
    PricePoint,
    ScoredOffer,
    ScrapeResult,
    SearchResponse,
    SourceResult,
    StoreStatus,
    UnifiedProductItem,
    UnifiedProductOffer,
    VariantResult,
    utcnow,
)
from .normalize import normalize_offer_specs
from .pricing import compute_history_stats


def _cache_key(query: str, adapters: Optional[List[BaseStoreAdapter]] = None) -> str:
    norm_q = " ".join(query.strip().lower().split())
    store_ids = sorted(a.store_id for a in adapters) if adapters else []
    raw = f"{norm_q}|{','.join(store_ids)}"
    return hashlib.sha256(raw.encode()).hexdigest()
from .query_parser import parse_query
from .scoring import (
    compute_confidence,
    compute_deal_score,
    compute_discount_status,
    compute_overall_value,
    compute_requirement_match_score,
    compute_use_case_fit,
    compute_verified_discount,
    detect_fake_discount,
    price_competitiveness,
)
from .empirical_scorer import PriceObservation

CACHE_TTL = timedelta(minutes=settings.search_cache_ttl_minutes)


def real_adapters() -> List[BaseStoreAdapter]:
    """The adapter set used by the Telegram bot / production search: real
    scrapers plus the community deal feed. Import is local to avoid a hard
    dependency on bs4/feedparser/duckduckgo_search for anyone only using
    the mock-catalog demo build."""
    from .adapters.scrapers.amazon_in import AmazonInAdapter
    from .adapters.scrapers.deal_feed import DealFeedAdapter
    from .adapters.scrapers.flipkart import FlipkartAdapter
    from .adapters.scrapers.croma import CromaAdapter
    from .adapters.scrapers.reliance_digital import RelianceDigitalAdapter
    from .adapters.scrapers.tatacliq import TataCliqAdapter
    from .adapters.scrapers.snapdeal import SnapdealAdapter
    from .adapters.scrapers.myntra import MyntraAdapter
    from .adapters.scrapers.ajio import AjioAdapter
    from .adapters.scrapers.meesho import MeeshoAdapter
    from .config import settings

    adapters = [AmazonInAdapter(), FlipkartAdapter(), DealFeedAdapter()]
    if settings.croma_enabled:
        adapters.append(CromaAdapter())
    if settings.reliance_digital_enabled:
        adapters.append(RelianceDigitalAdapter())
    if settings.tatacliq_enabled:
        adapters.append(TataCliqAdapter())
    if settings.snapdeal_enabled:
        adapters.append(SnapdealAdapter())
    if settings.myntra_enabled:
        adapters.append(MyntraAdapter())
    if settings.ajio_enabled:
        adapters.append(AjioAdapter())
    if settings.meesho_enabled:
        adapters.append(MeeshoAdapter())
    return adapters


async def run_search_with_fallback(query: str, use_cache: bool = True) -> SearchResponse:
    """Runs the real adapters; if literally nothing came back (all stores
    blocked/empty), retries once with the free DuckDuckGo web-search
    fallback added in, per the product's zero-cost fallback requirement.
    Bot handlers should call this instead of run_search directly."""
    from .adapters.scrapers.ddg_fallback import DuckDuckGoFallbackAdapter

    response = await run_search(query, real_adapters(), use_cache=use_cache)
    if response.total_matches == 0:
        try:
            fallback_resp = await asyncio.wait_for(
                run_search(query, [DuckDuckGoFallbackAdapter()], use_cache=False),
                timeout=8.0,
            )
            if fallback_resp.total_matches > 0:
                response = fallback_resp
                response.warnings.append("No direct catalog matches — showing free web-search results instead.")
            elif fallback_resp.warnings:
                response.warnings.extend(fallback_resp.warnings)
        except asyncio.TimeoutError:
            response.warnings.append("Web search fallback timed out.")
        except Exception as exc:
            logger.warning("DuckDuckGo fallback failed: %s", exc)
            response.warnings.append("Web search fallback unavailable.")
    return response


async def run_search(
    query: str,
    adapters: List[BaseStoreAdapter],
    use_cache: bool = True,
    intent: Optional[ParsedIntent] = None,
) -> SearchResponse:
    import time
    overall_t0 = time.perf_counter()
    if intent is None:
        intent = parse_query(query)

    search_term = intent.clean_query or (intent.generated_store_queries[0] if intent.generated_store_queries else query)

    # When budget ceiling is specified, ensure store scrapers query within budget
    if intent.max_price and intent.max_price > 0:
        lowered_st = search_term.lower()
        if not re.search(r"\b(under|below|less\s+than|upto|\d{4,6})\b", lowered_st):
            search_term = f"{search_term} under {int(intent.max_price)}"

    cache_key = _cache_key(query, adapters)
    if use_cache:
        cached = db.cache_get(cache_key, CACHE_TTL)
        if cached:
            cached_resp = SearchResponse.model_validate_json(cached)
            if not cached_resp.products and cached_resp.results:
                cached_resp.products = _build_unified_products(cached_resp.results)
                all_prices = [p.price for p in cached_resp.products]
                cached_resp.best_price = min(all_prices) if all_prices else None
                all_stores = {so.store_id for p in cached_resp.products for so in p.all_store_offers}
                cached_resp.stores_compared = len(all_stores) if all_stores else cached_resp.sources_successful
            return cached_resp

    import time
    from .services import circuit_breaker

    STORE_NAMES = {
        "amazon_in": "Amazon",
        "flipkart": "Flipkart",
        "myntra": "Myntra",
        "ajio": "Ajio",
        "meesho": "Meesho",
        "tatacliq": "Tata CLiQ",
        "snapdeal": "Snapdeal",
        "croma": "Croma",
        "reliance_digital": "Reliance Digital",
        "desidime_feed": "DesiDime",
        "duckduckgo": "Web search",
    }

    active_adapters: List[BaseStoreAdapter] = []
    circuit_breaker_warnings: List[str] = []
    source_results: List[SourceResult] = []

    for a in adapters:
        if not circuit_breaker.is_adapter_available(a.store_id):
            s_name = STORE_NAMES.get(a.store_id, getattr(a, "store_name", a.store_id))
            circuit_breaker_warnings.append(f"Store adapter '{s_name}' is currently paused by circuit breaker.")
            source_results.append(
                SourceResult(
                    store_id=a.store_id,
                    store_name=s_name,
                    status=StoreStatus.BLOCKED,
                    offers_count=0,
                    response_ms=0,
                    fetched_at=None,
                    from_cache=False,
                    error="Store adapter is currently paused by circuit breaker.",
                )
            )
        else:
            active_adapters.append(a)

    sem = asyncio.Semaphore(6)

    async def _safe_adapter_search(a: BaseStoreAdapter) -> tuple[ScrapeResult, int]:
        async with sem:
            t0 = time.perf_counter()
            timeout_cfg = getattr(settings, "adapter_timeout_seconds", 12.0)
            if hasattr(settings, "interactive_scraper_timeout_seconds") and settings.interactive_scraper_timeout_seconds < timeout_cfg:
                timeout_cfg = settings.interactive_scraper_timeout_seconds
            scraper_timeout = timeout_cfg
            store_display = STORE_NAMES.get(a.store_id, getattr(a, "store_name", a.store_id))
            try:
                res = await asyncio.wait_for(a.search(search_term), timeout=scraper_timeout)
                elapsed = int((time.perf_counter() - t0) * 1000.0)
                ok = res.status in (StoreStatus.SUCCESS, StoreStatus.NO_RESULTS)
                circuit_breaker.record_adapter_result(
                    a.store_id,
                    ok,
                    latency_ms=elapsed,
                    error_message=res.error_message if not ok else None,
                )
                print(f"[PERF] {store_display}: {elapsed} ms", flush=True)
                logger.info(
                    "[SEARCH_PROVIDER] query='%s' provider='%s' status='%s' time_ms=%d items=%d cb_state='%s' failure_reason='%s'",
                    search_term,
                    store_display,
                    res.status.value,
                    elapsed,
                    len(res.offers),
                    circuit_breaker.get_circuit_state(a.store_id),
                    res.error_message or "none",
                )
                return res, elapsed
            except asyncio.TimeoutError:
                elapsed = int((time.perf_counter() - t0) * 1000.0)
                timeout_msg = f"Timed out after {scraper_timeout:.1f}s"
                circuit_breaker.record_adapter_result(a.store_id, False, latency_ms=elapsed, error_message=timeout_msg)
                print(f"[SEARCH] {store_display} timeout — continuing", flush=True)
                print(f"[PERF] {store_display}: {elapsed} ms", flush=True)
                logger.warning("[SCRAPER] %s timed out after %.1fs for query '%s' — isolated", store_display, scraper_timeout, query)
                logger.warning(
                    "[SEARCH_PROVIDER] query='%s' provider='%s' status='TIMEOUT' time_ms=%d items=0 cb_state='%s' failure_reason='%s'",
                    search_term,
                    store_display,
                    elapsed,
                    circuit_breaker.get_circuit_state(a.store_id),
                    timeout_msg,
                )
                return ScrapeResult(store_id=a.store_id, store_name=a.store_name, status=StoreStatus.TIMEOUT, error_message=timeout_msg, offers=[]), elapsed
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                elapsed = int((time.perf_counter() - t0) * 1000.0)
                err_msg = str(exc)
                circuit_breaker.record_adapter_result(a.store_id, False, latency_ms=elapsed, error_message=err_msg)
                print(f"[PERF] {store_display}: {elapsed} ms", flush=True)
                err_str = err_msg.lower()
                status = StoreStatus.RATE_LIMITED if ("429" in err_str or "rate" in err_str) else StoreStatus.PARSER_ERROR
                logger.warning(
                    "[SEARCH_PROVIDER] query='%s' provider='%s' status='%s' time_ms=%d items=0 cb_state='%s' failure_reason='%s'",
                    search_term,
                    store_display,
                    status.value,
                    elapsed,
                    circuit_breaker.get_circuit_state(a.store_id),
                    err_msg,
                )
                return ScrapeResult(store_id=a.store_id, store_name=a.store_name, status=status, error_message=err_msg, offers=[]), elapsed

    tasks = [asyncio.create_task(_safe_adapter_search(a)) for a in active_adapters]
    try:
        raw_outcomes = await asyncio.gather(*tasks) if tasks else []
    except asyncio.CancelledError:
        logger.info("[ORCHESTRATOR] Search for '%s' cancelled. Cleaning up %d pending adapter tasks.", query, len(tasks))
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise

    scrape_results: List[ScrapeResult] = []
    for r, ms in raw_outcomes:
        scrape_results.append(r)
        source_results.append(
            SourceResult(
                store_id=r.store_id,
                store_name=STORE_NAMES.get(r.store_id, getattr(r, "store_name", r.store_id)),
                status=r.status,
                offers_count=len(r.offers),
                response_ms=ms,
                fetched_at=utcnow(),
                from_cache=False,
                error=r.error_message,
            )
        )

    STORE_NAMES = {
        "amazon_in": "Amazon",
        "flipkart": "Flipkart",
        "myntra": "Myntra",
        "ajio": "AJIO",
        "meesho": "Meesho",
        "tatacliq": "Tata CLiQ",
        "snapdeal": "Snapdeal",
        "croma": "Croma",
        "reliance_digital": "Reliance Digital",
        "desidime_feed": "DesiDime",
        "duckduckgo": "Web search",
    }

    sources_checked = len(adapters)
    sources_successful = sum(1 for r in scrape_results if r.status in (StoreStatus.SUCCESS, StoreStatus.NO_RESULTS))
    source_errors = [
        f"{STORE_NAMES.get(r.store_id, getattr(r, 'store_name', r.store_id))}: " + (
            "temporarily blocked" if r.status == StoreStatus.BLOCKED
            else "captcha challenge" if r.status == StoreStatus.CAPTCHA
            else "rate limited" if r.status == StoreStatus.RATE_LIMITED
            else "timed out" if r.status == StoreStatus.TIMEOUT
            else "parser error" if r.status == StoreStatus.PARSER_ERROR
            else "unavailable"
        )
        for r in scrape_results
        if r.status not in (StoreStatus.SUCCESS, StoreStatus.NO_RESULTS)
    ]

    normalized_offers: List[NormalizedOffer] = []
    for result in scrape_results:
        for raw in result.offers:
            specs = normalize_offer_specs(raw, hint_brand=intent.brand)
            price = raw.raw_price or 0.0
            final_price = price + (raw.shipping_cost or 0.0)
            key_str = f"{raw.store_id}:{raw.url}"
            off_id = hashlib.sha256(key_str.encode("utf-8")).hexdigest()
            normalized_offers.append(
                NormalizedOffer(
                    offer_id=off_id,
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
                    rating=getattr(raw, "rating", getattr(raw, "product_rating", None)),
                    product_rating=getattr(raw, "product_rating", None),
                    review_count=getattr(raw, "review_count", None),
                    specs=specs,
                    gtin_ean=raw.gtin_ean,
                    sku=raw.sku,
                    image_url=raw.image_url,
                    extraction_method=raw.extraction_method,
                    checked_at=raw.checked_at,
                )
            )

    # Discard any offer whose URL is fake, mock, or otherwise not reachable, or price is not positive
    valid_offers = [
        o for o in normalized_offers
        if is_valid_product_url(o.url) and o.final_price > 0
    ]

    from .requirements import check_offer_requirements, OfferEligibility
    from collections import Counter

    qualified_offers: List[NormalizedOffer] = []
    unverified_offers: List[NormalizedOffer] = []
    offer_unv_fields_map: Dict[str, List[str]] = {}
    excluded_counts: Counter = Counter()

    for o in valid_offers:
        eligibility, checks, unv_f = check_offer_requirements(o, intent)
        if eligibility == OfferEligibility.EXCLUDED:
            mismatches = [c.evidence for c in checks if c.verdict == "VERIFIED_MISMATCH"]
            reason = mismatches[0] if mismatches else "Requirement mismatch"
            excluded_counts[reason] += 1
        elif eligibility == OfferEligibility.UNVERIFIED:
            unverified_offers.append(o)
            offer_unv_fields_map[o.offer_id] = unv_f
        else:
            qualified_offers.append(o)

    def _derive_group_specs(group: List[NormalizedOffer]) -> NormalizedSpecs:
        base = group[0].specs.model_copy()
        fields_to_check = [
            "brand", "model", "storage", "ram", "color", "screen_size",
            "gpu", "cpu", "generation", "bundle", "product_type", "gender",
            "fashion_fit", "fashion_style", "fashion_size"
        ]
        for f in fields_to_check:
            vals = {getattr(o.specs, f) for o in group if getattr(o.specs, f) is not None}
            if len(vals) == 1:
                setattr(base, f, next(iter(vals)))
            elif len(vals) > 1:
                setattr(base, f, None)
        return base

    def _process_groups(offer_list: List[NormalizedOffer], is_unverified: bool = False) -> List[VariantResult]:
        groups = group_offers_into_variants(offer_list, category=intent.category)
        res_list: List[VariantResult] = []
        for group in groups:
            group_specs = _derive_group_specs(group)
            variant_key = group_specs.variant_key()
            prod_id = hashlib.sha256(variant_key.encode("utf-8")).hexdigest()
            history_points = _history_points_for_group(variant_key, group)
            history_stats = compute_history_stats(history_points)

            observations = [
                PriceObservation(price=p.price, mrp=p.mrp, store_id="history", observed_at=p.observed_at)
                for p in history_points
            ]
            for o in group:
                observations.append(
                    PriceObservation(price=o.final_price, mrp=o.mrp, store_id=o.store_id, observed_at=o.checked_at)
                )

            from .models import Availability
            in_stock_competitors = [o.final_price for o in group if o.availability == Availability.IN_STOCK]

            scored_offers: List[ScoredOffer] = []
            for offer in group:
                avail_val = offer.availability.value if hasattr(offer.availability, "value") else str(offer.availability)
                iso_ts = offer.checked_at.isoformat() if hasattr(offer.checked_at, "isoformat") else str(offer.checked_at)
                p_basis = getattr(offer, "price_basis", "currency_marked")
                if avail_val.lower() == "in_stock" and p_basis != "unknown" and offer.final_price > 0:
                    ext_val = offer.extraction_method.value if hasattr(offer.extraction_method, "value") else str(offer.extraction_method)
                    all_observations.append((
                        variant_key, offer.store_id, offer.final_price, offer.mrp, iso_ts,
                        variant_key, iso_ts, avail_val, offer.seller_name, offer.offer_id,
                        ext_val, iso_ts, 1
                    ))
                confidence = compute_confidence(offer)
                fake_flag = detect_fake_discount(offer.final_price, offer.mrp, history_stats)
                other_comps = [p for p in in_stock_competitors if p != offer.final_price] or in_stock_competitors
                score_out = compute_deal_score(
                    offer,
                    history_stats,
                    confidence,
                    competitor_prices=other_comps,
                    observations=observations,
                )
                score, verdict, explanation = score_out.score, score_out.verdict, score_out.explanation
                emp = getattr(score_out, "empirical", None)
                req_score = compute_requirement_match_score(offer, intent)
                uc_score = compute_use_case_fit(offer, intent)
                disc_status = compute_discount_status(offer.final_price, offer.mrp, history_stats, fake_flag).value
                overall_val = compute_overall_value(req_score, uc_score, score)
                data_conf = (
                    "HIGH" if (history_stats and history_stats.days_of_data >= 30 and getattr(history_stats, "sufficient", True))
                    else ("MEDIUM" if (history_stats and history_stats.days_of_data >= 7 and getattr(history_stats, "sufficient", True))
                    else "LOW")
                )
                val_score = price_competitiveness(offer.final_price, history_stats.avg_30d) or (score if score is not None else 50.0)
                scored_offers.append(
                    ScoredOffer(
                        offer=offer,
                        history=history_stats,
                        fake_discount=fake_flag,
                        confidence=confidence,
                        deal_score=score,
                        verdict=verdict,
                        explanation=explanation,
                        recommendation=emp.recommendation.value if emp else None,
                        confidence_level=emp.confidence.value if emp else None,
                        confidence_score=emp.confidence_score if emp else None,
                        subscores=emp.subscores.model_dump() if emp else None,
                        evidence=emp.evidence.model_dump() if emp else None,
                        summary_rationale=emp.summary_rationale if emp else None,
                        empirical_deal_score=emp.deal_score if emp else None,
                        requirement_match_score=req_score,
                        use_case_fit_score=uc_score,
                        deal_quality_score=score,
                        value_score=round(val_score, 1),
                        overall_value=overall_val,
                        data_confidence=data_conf,
                        discount_status=disc_status,
                    )
                )

            best = _pick_best_offer(scored_offers)
            group_unv = []
            if is_unverified:
                for o in group:
                    group_unv.extend(offer_unv_fields_map.get(o.offer_id, []))
                group_unv = list(dict.fromkeys(group_unv))

            res_list.append(
                VariantResult(
                    variant_key=variant_key,
                    product_id=prod_id,
                    canonical_title=canonical_title(group_specs, group[0].source_title),
                    specs=group_specs,
                    image_url=next((o.offer.image_url for o in scored_offers if o.offer.image_url), None),
                    best_offer=best,
                    all_offers=sorted(scored_offers, key=lambda so: so.offer.final_price),
                    total_offers=len(scored_offers),
                    sources_checked=sources_checked,
                    requirement_match_score=best.requirement_match_score,
                    use_case_fit_score=best.use_case_fit_score,
                    deal_quality_score=best.deal_quality_score,
                    value_score=best.value_score,
                    overall_value=best.overall_value,
                    data_confidence=best.data_confidence,
                    discount_status=best.discount_status,
                    unverified_fields=group_unv,
                    eligibility="UNVERIFIED" if is_unverified else "QUALIFIED",
                )
            )
        return res_list

    all_observations: List[tuple] = []
    variant_results = _process_groups(qualified_offers, is_unverified=False)
    unverified_variant_results = _process_groups(unverified_offers, is_unverified=True)

    from .models import Availability

    def _variant_sort_key(vr: VariantResult):
        best = vr.best_offer
        in_stock = 1 if best.offer.availability == Availability.IN_STOCK else 0
        req_score = vr.requirement_match_score if vr.requirement_match_score is not None else 50.0
        val_score = vr.overall_value if vr.overall_value is not None else 50.0
        deal_score = best.deal_score if best.deal_score is not None else -1.0
        confidence = best.confidence.overall if hasattr(best, "confidence") and best.confidence else 0.5
        return (in_stock, round(req_score, 1), round(val_score, 1), deal_score, confidence)

    variant_results.sort(key=_variant_sort_key, reverse=True)
    unverified_variant_results.sort(key=_variant_sort_key, reverse=True)

    # Persist price observations, products, and offers in a background task
    batch_obs, batch_prods, batch_offs = _prepare_batch_persistence_data(
        variant_results + unverified_variant_results, all_observations, intent
    )
    if batch_obs or batch_prods or batch_offs:
        async def _do_persist():
            try:
                await asyncio.to_thread(db.batch_persist_search_results, batch_obs, batch_prods, batch_offs)
            except Exception as exc:
                logger.warning("[ORCHESTRATOR] Batch persistence error: %s", exc)
        task = asyncio.create_task(_do_persist())
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)

    # Background Stale-While-Revalidate: if this search found 0 results due to store errors,
    # serve the previously cached results if available (only when use_cache is True)
    if use_cache and len(variant_results) == 0 and sources_successful < sources_checked:
        stale_json = db.cache_get_stale(cache_key)
        if stale_json:
            try:
                stale_resp = SearchResponse.model_validate_json(stale_json)
                if stale_resp.total_matches > 0:
                    stale_resp.warnings = [
                        "Stores are temporarily slow — showing previously verified deals from cache."
                    ]
                    return stale_resp
            except Exception:
                pass

    unified_products = _build_unified_products(variant_results)
    all_prices = [p.price for p in unified_products] + [
        so.price for p in unified_products for so in p.all_store_offers
    ]
    best_price_overall = min(all_prices) if all_prices else None
    all_stores = {so.store_id for p in unified_products for so in p.all_store_offers}

    if sources_checked > 0 and sources_successful == 0:
        status_str = "all_failed"
    elif variant_results:
        status_str = "partial" if sources_successful < sources_checked else "success"
    else:
        status_str = "partial" if (sources_successful < sources_checked and sources_successful > 0) else "no_results"

    total_search_ms = int((time.perf_counter() - overall_t0) * 1000.0)
    logger.info(
        "[SEARCH_SUMMARY] query='%s' duration_ms=%d status='%s' total_matches=%d stores_checked=%d stores_successful=%d",
        query,
        total_search_ms,
        status_str,
        len(variant_results),
        sources_checked,
        sources_successful,
    )

    response = SearchResponse(
        query=query,
        status=status_str,
        search_time_ms=total_search_ms,
        stores_compared=len(all_stores) if all_stores else sources_successful,
        best_price=best_price_overall,
        products=unified_products,
        parsed_intent=intent,
        sources_checked=sources_checked,
        sources_successful=sources_successful,
        source_errors=source_errors,
        total_matches=len(variant_results),
        results=variant_results,
        unverified_results=unverified_variant_results,
        excluded_summary=[{"reason": r, "count": c} for r, c in sorted(excluded_counts.items())],
        warnings=_build_warnings(intent, variant_results, sources_successful, sources_checked, scrape_results) + circuit_breaker_warnings,
        source_results=source_results,
    )

    if use_cache and len(variant_results) > 0 and not circuit_breaker_warnings:
        db.cache_set(cache_key, response.model_dump_json())
    return response


def _build_unified_products(variant_results: List[VariantResult]) -> List[UnifiedProductItem]:
    items: List[UnifiedProductItem] = []
    for vr in variant_results:
        best = vr.best_offer
        best_o = best.offer
        all_store_offers: List[UnifiedProductOffer] = []
        for so in vr.all_offers:
            o = so.offer
            disc = round(((o.mrp - o.final_price) / o.mrp) * 100, 2) if (o.mrp and o.mrp > o.final_price) else None
            ver_pct, ver_basis = compute_verified_discount(o.final_price, so.history) if hasattr(so, "history") and so.history else (None, "insufficient price history")
            r_name = getattr(o, "store_name", o.store_id)
            c_state = circuit_breaker_manager.get_state(r_name)
            is_in_stock = (o.availability.value == "in_stock" if hasattr(o.availability, "value") else str(o.availability) == "in_stock")
            v_stat, d_fresh = format_freshness_and_status(
                observed_at=o.checked_at if hasattr(o, "checked_at") else datetime.now(timezone.utc),
                circuit_state=c_state,
                in_stock=is_in_stock,
            )
            all_store_offers.append(
                UnifiedProductOffer(
                    store=o.store_name,
                    store_id=o.store_id,
                    price=o.final_price,
                    mrp=o.mrp,
                    discount_percent=disc,
                    store_url=o.url,
                    affiliate_url=getattr(o, "affiliate_url", None),
                    availability=o.availability.value if hasattr(o.availability, "value") else str(o.availability),
                    seller_name=o.seller_name,
                    seller_rating=o.seller_rating,
                    last_checked=o.checked_at.isoformat() if hasattr(o.checked_at, "isoformat") else str(o.checked_at),
                    match_confidence=getattr(o, "match_confidence", None),
                    match_method=getattr(o, "match_method", None),
                    displayed_discount_pct=disc,
                    verified_discount_pct=ver_pct,
                    verified_discount_basis=ver_basis,
                    retailer_name=r_name,
                    currency=getattr(o, "currency", "INR") or "INR",
                    in_stock=is_in_stock,
                    verification_status=v_stat,
                    data_freshness=d_fresh,
                )
            )

        best_disc = round(((best_o.mrp - best_o.final_price) / best_o.mrp) * 100, 2) if (best_o.mrp and best_o.mrp > best_o.final_price) else None
        best_ver_pct, best_ver_basis = compute_verified_discount(best_o.final_price, best.history) if hasattr(best, "history") and best.history else (None, "insufficient price history")
        stores_count = len({o.store_id for o in all_store_offers})
        min_p = min((o.price for o in all_store_offers), default=best_o.final_price)

        from .services.price_explanation import generate_price_intelligence_explanation
        price_exp = generate_price_intelligence_explanation(
            current_price=best_o.final_price,
            mrp=best_o.mrp,
            history_stats=best.history if hasattr(best, "history") else None,
            deal_score=best.deal_score,
            recommendation_override=getattr(best, "recommendation", None),
            distinct_stores=stores_count,
            last_updated_at=best_o.checked_at.isoformat() if hasattr(best_o.checked_at, "isoformat") else str(best_o.checked_at),
        )

        # Same-product-cheaper calculation
        cheapest_offer = min(all_store_offers, key=lambda x: x.price) if all_store_offers else None
        if cheapest_offer and cheapest_offer.price < best_o.final_price:
            cheapest_savings = round(best_o.final_price - cheapest_offer.price, 2)
            cheapest_store = cheapest_offer.store
        else:
            cheapest_savings = None
            cheapest_store = None

        items.append(
            UnifiedProductItem(
                title=vr.canonical_title,
                brand=vr.specs.brand,
                model=vr.specs.model,
                variant_key=vr.variant_key,
                image_url=vr.image_url or getattr(best_o, "image_url", None),
                price=best_o.final_price,
                mrp=best_o.mrp,
                discount_percent=best_disc,
                currency=best_o.currency or "INR",
                store=best_o.store_name,
                store_url=best_o.url,
                availability=best_o.availability.value if hasattr(best_o.availability, "value") else str(best_o.availability),
                rating=best_o.seller_rating,
                reviews=None,
                deal_score=round(best.deal_score, 1) if best.deal_score is not None else None,
                price_confidence=round(best.confidence.overall, 2),
                requirement_match_score=vr.requirement_match_score,
                deal_quality_score=vr.deal_quality_score,
                value_score=vr.value_score,
                last_checked=best_o.checked_at.isoformat() if hasattr(best_o.checked_at, "isoformat") else str(best_o.checked_at),
                source=best_o.store_id,
                stores_compared=stores_count,
                best_price=min_p,
                all_store_offers=all_store_offers,
                recommendation=getattr(best, "recommendation", None) or (best.verdict.value if hasattr(best, "verdict") and best.verdict else "INSUFFICIENT_DATA"),
                confidence_level=getattr(best, "confidence_level", None) or "NONE",
                confidence_score=getattr(best, "confidence_score", None) or round(best.confidence.overall, 2),
                subscores=getattr(best, "subscores", None),
                evidence=getattr(best, "evidence", None),
                summary_rationale=getattr(best, "summary_rationale", None) or best.explanation,
                score_updated_at=datetime.now(timezone.utc).isoformat(),
                match_confidence=getattr(best_o, "match_confidence", None),
                match_method=getattr(best_o, "match_method", None),
                displayed_discount_pct=best_disc,
                verified_discount_pct=best_ver_pct,
                verified_discount_basis=best_ver_basis or price_exp["historical_comparison"]["reference_label"],
                cheapest_elsewhere_savings=cheapest_savings,
                cheapest_elsewhere_store=cheapest_store,
                price_explanation=price_exp,
                hbpr_score=getattr(best, "hbpr_score", None) or getattr(vr, "hbpr_score", None),
                recommendation_badge=getattr(best, "recommendation_badge", None) or getattr(vr, "recommendation_badge", None),
                badge_label=getattr(best, "badge_label", None) or getattr(vr, "badge_label", None),
                attribution_text=getattr(best, "attribution_text", None) or getattr(vr, "attribution_text", None),
                hbpr_subscores=getattr(best, "hbpr_subscores", None) or getattr(vr, "hbpr_subscores", None),
            )
        )
    return items


def _prepare_batch_persistence_data(
    variant_results: List[VariantResult],
    all_observations: List[tuple],
    intent: Optional[ParsedIntent] = None,
) -> tuple[List[tuple], List[dict], List[dict]]:
    products_data: List[dict] = []
    offers_data: List[dict] = []
    now_iso = datetime.now(timezone.utc).isoformat()

    for vr in variant_results:
        best_emp = getattr(vr.best_offer, "evidence", None) or {}
        specs_dict = vr.specs.model_dump() if hasattr(vr.specs, "model_dump") else {}
        prod_id = hashlib.sha256(vr.variant_key.encode("utf-8")).hexdigest()

        products_data.append({
            "product_id": prod_id,
            "variant_key": vr.variant_key,
            "canonical_title": vr.canonical_title,
            "brand": vr.specs.brand,
            "category": getattr(vr, "category", None) or (intent.category if intent else None),
            "storage": specs_dict.get("storage"),
            "ram": specs_dict.get("ram"),
            "color": specs_dict.get("color"),
            "gpu": specs_dict.get("gpu"),
            "screen_size": specs_dict.get("screen_size"),
            "cpu": specs_dict.get("cpu"),
            "image_url": vr.image_url,
            "now_iso": now_iso,
            "score_ts": now_iso,
            "deal_score": vr.best_offer.deal_score if vr.best_offer else None,
            "recommendation": vr.best_offer.recommendation if vr.best_offer else None,
            "confidence_level": vr.best_offer.confidence_level if vr.best_offer else None,
            "confidence_score": vr.best_offer.confidence_score if vr.best_offer else None,
            "median_90d": best_emp.get("rolling_median_90d"),
            "min_90d": best_emp.get("historical_min_90d"),
            "max_90d": best_emp.get("historical_max_90d"),
            "q1_price": best_emp.get("q1"),
            "q3_price": best_emp.get("q3"),
        })

        for so in vr.all_offers:
            key_str = f"{so.offer.store_id}:{so.offer.url}"
            offer_id = hashlib.sha256(key_str.encode("utf-8")).hexdigest()
            avail = so.offer.availability.value if hasattr(so.offer.availability, "value") else str(so.offer.availability)
            ext_meth = so.offer.extraction_method.value if hasattr(so.offer.extraction_method, "value") else str(so.offer.extraction_method)
            offers_data.append({
                "offer_id": offer_id,
                "product_id": prod_id,
                "store_id": so.offer.store_id,
                "store_name": so.offer.store_name,
                "url": so.offer.url,
                "current_price": so.offer.final_price,
                "mrp": so.offer.mrp,
                "availability": avail,
                "seller_name": so.offer.seller_name,
                "seller_rating": so.offer.seller_rating,
                "extraction_method": ext_meth,
                "affiliate_url": getattr(so.offer, "affiliate_url", None),
                "has_affiliate_link": bool(getattr(so.offer, "affiliate_url", None)),
                "now_iso": now_iso,
            })

    return all_observations, products_data, offers_data


PARSER_TO_MATRIX_CATEGORY: Dict[str, str] = {
    "laptop": "laptops",
    "laptops": "laptops",
    "notebook": "laptops",
    "gaming_laptop": "laptops",
    "gaming laptop": "laptops",
    "mobile": "smartphones",
    "mobiles": "smartphones",
    "smartphone": "smartphones",
    "smartphones": "smartphones",
    "phone": "smartphones",
    "smartphones/mobile phones": "smartphones",
    "mobile phone": "smartphones",
    "mobile phones": "smartphones",
    "computer": "computers",
    "computers": "computers",
    "desktop": "computers",
    "desktops": "computers",
    "tv": "tvs",
    "tvs": "tvs",
    "television": "tvs",
    "audio": "audio",
    "headphone": "audio",
    "headphones": "audio",
    "earbuds": "audio",
    "wireless earbuds": "audio",
    "camera": "cameras",
    "cameras": "cameras",
    "home_appliances": "home_appliances",
    "appliances": "home_appliances",
    "kitchen": "kitchen",
    "furniture": "furniture",
    "clothing": "fashion",
    "fashion": "fashion",
    "apparel": "fashion",
    "boys shirts": "fashion",
    "boys clothing/shirts": "fashion",
    "footwear": "footwear",
    "shoes": "footwear",
    "sneakers": "footwear",
    "beauty": "beauty",
    "pc_components": "pc_components",
    "components": "pc_components",
}


def _apply_intent_filters(offers: List[NormalizedOffer], intent: ParsedIntent) -> List[NormalizedOffer]:
    """Hard filters from the parsed query. Deliberately conservative: only
    filter on a field when we're confident we extracted it correctly, and
    only drop an offer when it CLEARLY violates a stated constraint.
    Unknown or ambiguous fields (NOT_VERIFIED) stay in the pool."""
    import re
    from .taxonomy import is_accessory, DEVICE_PRODUCT_TYPES, _LAPTOP_NEGATIVE_RE, _PHONE_NEGATIVE_RE, classify_product_type

    # Canonical category slug mapping (parser -> category_matrix)
    cat_query = (intent.category or intent.requested_product_type or "").lower().strip()
    canonical_cat = PARSER_TO_MATRIX_CATEGORY.get(cat_query, cat_query)

    out = []
    for o in offers:
        # Price filtering: drop offers exceeding budget constraints
        if intent.max_price and o.final_price > intent.max_price * 1.02:
            continue
        if intent.min_price and o.final_price < intent.min_price * 0.98:
            continue
        if intent.brand and o.specs.brand and o.specs.brand.lower() != intent.brand.lower():
            continue

        lowered_title = o.source_title.lower()

        # Hard eligibility gate: Canonical Category & Product type & Accessories
        if canonical_cat == "laptops":
            if not intent.accessory_allowed:
                # 1. Negative category check on title (bags, sleeves, stands, mice, etc.)
                if _LAPTOP_NEGATIVE_RE.search(lowered_title):
                    continue
                # 2. Price sanity check (no genuine laptop in India under Rs. 10,000)
                if o.final_price < 10000.0:
                    continue
                # 3. Canonical product_type verification
                offer_pt = getattr(o.specs, "product_type", None)
                if not offer_pt:
                    offer_pt = classify_product_type(o.source_title, price=o.final_price)
                if offer_pt and offer_pt != "laptop":
                    continue
        elif canonical_cat == "smartphones":
            if not intent.accessory_allowed:
                if re.search(r"\b(back\s*cover|mobile\s*case|phone\s*case|screen\s*protector|tempered\s*glass|charging\s*cable|watch\s*strap)\b", lowered_title):
                    continue
                if re.search(r"\b(smartwatch|smart\s*watch|fitness\s*band)\b", lowered_title):
                    continue
                offer_pt = getattr(o.specs, "product_type", None)
                if not offer_pt:
                    offer_pt = classify_product_type(o.source_title, price=o.final_price)
                if offer_pt and offer_pt in DEVICE_PRODUCT_TYPES and offer_pt not in ("smartphone", "mobile phone"):
                    continue

        if intent.requested_product_type:
            offer_pt = getattr(o.specs, "product_type", None)
            if not offer_pt:
                offer_pt = classify_product_type(o.source_title, price=o.final_price)
            if offer_pt:
                # If query requested a device and accessories are NOT explicitly allowed
                if intent.requested_product_type in DEVICE_PRODUCT_TYPES and not intent.accessory_allowed:
                    if is_accessory(offer_pt):
                        continue  # Exclude accessory masquerading as device
                    if offer_pt in DEVICE_PRODUCT_TYPES and offer_pt != intent.requested_product_type:
                        continue  # Exclude mismatched device (e.g. laptop for smartphone query)
                # If query explicitly requested an accessory
                elif is_accessory(intent.requested_product_type):
                    if offer_pt in DEVICE_PRODUCT_TYPES:
                        continue  # Exclude device when accessory was explicitly requested
                    if not is_accessory(offer_pt) and offer_pt != "other_accessory":
                        continue

        # Gender filtering: Drop ONLY when there is an explicit opposite gender conflict
        if intent.gender:
            offer_gender = (getattr(o.specs, "gender", None) or "").lower()
            if intent.gender == "boys":
                if offer_gender in ("women", "girls"):
                    continue
                if re.search(r"\b(women|womens|women's|female|ladies|lady|girls|girl's)\b", lowered_title):
                    continue
            elif intent.gender == "girls":
                if offer_gender in ("men", "boys"):
                    continue
                if re.search(r"\b(men|mens|men's|male|gentlemen|gents|boys|boy's)\b", lowered_title):
                    continue
            elif intent.gender == "men":
                if offer_gender in ("women", "girls"):
                    continue
                if re.search(r"\b(women|womens|women's|female|ladies|lady|girls|girl's|baby)\b", lowered_title):
                    continue
            elif intent.gender == "women":
                if offer_gender in ("men", "boys"):
                    continue
                if re.search(r"\b(men|mens|men's|male|gentlemen|gents|boys|boy's|baby)\b", lowered_title):
                    continue

        # Age filtering (for fashion/kids searches): Inspect metadata gracefully
        if intent.age_min is not None or intent.age_max is not None:
            t_min = intent.age_min if intent.age_min is not None else intent.age_max
            t_max = intent.age_max if intent.age_max is not None else intent.age_min
            m_age_r = re.search(r"\b(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*(?:years?|yrs?|y)\b", lowered_title)
            m_age_s = re.search(r"\b(\d{1,2})\s*(?:years?|yrs?|y)\b", lowered_title)
            if m_age_r:
                p_min, p_max = int(m_age_r.group(1)), int(m_age_r.group(2))
                # Drop only if completely disjoint by more than 2 years
                if p_max < t_min - 2 or p_min > t_max + 2:
                    continue
            elif m_age_s:
                p_val = int(m_age_s.group(1))
                if p_val < t_min - 2 or p_val > t_max + 2:
                    continue

        # Spec filtering: mandatory requirements are enforced numerically.
        # Unknown values stay in the pool (UNVERIFIED, never assumed compliant
        # or non-compliant); only clear violations hard-drop the offer.
        from .requirements import normalize_requirements, evaluate_product_requirements

        spec_map = {}
        ram_val = getattr(o.specs, "ram", None)
        if ram_val:
            spec_map["ram"] = ram_val
        storage_val = getattr(o.specs, "storage", None)
        if storage_val:
            spec_map["storage"] = storage_val
        storage_type_val = getattr(o.specs, "storage_type", None)
        if storage_type_val:
            spec_map["storage_type"] = storage_type_val
        for field_name in ("gpu", "screen_size", "cpu", "os"):
            field_val = getattr(o.specs, field_name, None)
            if field_val:
                spec_map[field_name] = field_val

        reqdict = normalize_requirements(
            dict(intent.required_specs or {}),
            ram_min_gb=intent.ram_min_gb,
            storage_min_gb=intent.storage_min_gb,
            storage_type=intent.storage_type,
        )
        for req in (getattr(intent, "requirements", []) or []):
            if req.field not in reqdict and req.mandatory:
                reqdict[req.field] = req.value_canonical

        evaluation = evaluate_product_requirements(
            reqdict,
            product_specs=spec_map,
            product_text=o.source_title or "",
            price=o.final_price,
        )
        if not evaluation.eligible:
            continue

        out.append(o)
    return out


def _history_points_for_group(variant_key: str, group: List[NormalizedOffer]) -> List[PricePoint]:
    points: List[PricePoint] = []

    # Real observations persisted from previous searches — this accumulates
    # over time as users search for the same product, giving increasingly
    # accurate historical context without any synthetic/mock data.
    for row in db.get_history(variant_key):
        points.append(
            PricePoint(price=row["price"], mrp=row["mrp"], observed_at=datetime.fromisoformat(row["observed_at"]))
        )

    return points


def _pick_best_offer(scored_offers: List[ScoredOffer]) -> ScoredOffer:
    """Best != cheapest. We rank by (validity signals, then deal score),
    exactly per the product spec: a cheaper-but-unverified/out-of-stock
    offer must not beat a slightly pricier, verified, in-stock one."""

    def sort_key(so: ScoredOffer):
        from .models import Availability

        in_stock = 1 if so.offer.availability == Availability.IN_STOCK else 0
        score_sort = so.deal_score if so.deal_score is not None else -1.0
        return (in_stock, so.confidence.overall >= 0.6, score_sort, so.confidence.overall)

    return sorted(scored_offers, key=sort_key, reverse=True)[0]


def _build_warnings(
    intent: ParsedIntent,
    results: List[VariantResult],
    sources_successful: int,
    sources_checked: int,
    scrape_results: Optional[List[ScrapeResult]] = None,
) -> List[str]:
    warnings = []
    STORE_NAMES = {
        "amazon_in": "Amazon",
        "flipkart": "Flipkart",
        "croma": "Croma",
        "reliance_digital": "Reliance Digital",
        "tatacliq": "Tata CLiQ",
        "snapdeal": "Snapdeal",
        "desidime_feed": "DesiDime",
        "duckduckgo": "Web search",
    }
    if scrape_results:
        failed = [r for r in scrape_results if r.status not in (StoreStatus.SUCCESS, StoreStatus.NO_RESULTS)]
        succeeded = [r for r in scrape_results if r.status == StoreStatus.SUCCESS and len(r.offers) > 0]
        if failed and succeeded:
            f_names = " & ".join(dict.fromkeys(STORE_NAMES.get(r.store_id, r.store_id) for r in failed))
            s_names = " & ".join(dict.fromkeys(STORE_NAMES.get(r.store_id, r.store_id) for r in succeeded))
            warnings.append(f"{f_names} temporarily slow or unavailable — showing verified deals from {s_names}.")
        elif failed and not succeeded and not results:
            warnings.append("Stores are temporarily busy. Please try again in a few moments.")
    elif sources_successful < sources_checked:
        warnings.append(
            f"Only {sources_successful}/{sources_checked} stores returned results this time; some deals may be missing."
        )

    if not results and not warnings:
        warnings.append("No confidently-matched products found for this query. Try broadening your search.")
    return warnings
