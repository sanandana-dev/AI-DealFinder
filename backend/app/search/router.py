"""
Search Router: Coordinates Intent Classification, Category Strategy Selection,
Single-Flight Request Coalescing, LRU Caching, and Targeted Store Routing.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ..adapters.base import BaseStoreAdapter
from ..common.taxonomy import get_category, detect_category_from_text, TAXONOMY
from ..models import SearchResponse, VariantResult
from ..orchestrator import real_adapters, run_search, _build_unified_products
from .cache import search_lru_cache
from .intent import QueryIntent, QueryIntentType, classify_intent
from .intent_parser import parse_shopping_query
from .single_flight import single_flight_coalescer
from .strategies import get_strategy_for_category

logger = logging.getLogger("dealfinder.search.router")


class SearchRouter:
    """
    Unified entry point for search execution across all categories and intents.
    """

    def __init__(self, adapters: Optional[List[BaseStoreAdapter]] = None) -> None:
        self.coalescer = single_flight_coalescer
        self.cache = search_lru_cache
        self.adapters = adapters

    async def route_search(self, *args, **kwargs) -> SearchResponse:
        """Alias for route_and_search for backward/test compatibility."""
        return await self.route_and_search(*args, **kwargs)

    async def route_and_search(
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
    ) -> SearchResponse:
        """
        Execute search through the category-specialized pipeline.
        """
        start_time = time.perf_counter()

        # 1. Fast deterministic intent extraction (< 0.5ms)
        from ..query_parser import parse_query
        pq = parse_query(query)

        # Merge extracted budget into parameters if not explicitly overridden by client
        if max_price is None and pq.max_price is not None:
            max_price = pq.max_price
        elif max_price is not None:
            pq.max_price = max_price

        if min_price is None and pq.min_price is not None:
            min_price = pq.min_price
        elif min_price is not None:
            pq.min_price = min_price

        # 2. Classify Query Intent and Extract Entities
        intent: QueryIntent = classify_intent(
            query_str=query,
            category_override=category or (str(pq.category) if pq.category else None),
            subcategory_override=subcategory or pq.subcategory,
        )

        # Merge parameter overrides and extracted specs into intent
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

        # Determine target primary category
        primary_cat = intent.primary_category or (str(pq.category) if pq.category else None) or "electronics"
        sub_cat = intent.subcategory or pq.subcategory

        # 3. Select Category Strategy
        strategy = get_strategy_for_category(primary_cat)

        # 4. Check Cache with canonical intent key for equivalent searches
        cache_key = pq.canonical_cache_key()
        if use_cache and self.adapters is None:
            # Step 4a: Fast In-Memory LRU Cache check (< 1ms hit)
            mem_cached = await self.cache.get(cache_key)
            if mem_cached and getattr(mem_cached, "results", None) and mem_cached.status != "all_failed":
                logger.info(f"[SearchRouter] In-memory cache hit for '{query}' (canonical_key={cache_key})")
                return self._post_process_response(
                    mem_cached.model_copy(deep=True), intent, min_deal_score, sort_by, int((time.perf_counter() - start_time) * 1000)
                )

            # Step 4b: Persistent SQLite Cache check (15m TTL)
            from datetime import timedelta
            from .. import db as db_module
            db_cached = db_module.cache_get(cache_key, timedelta(minutes=15))
            if db_cached:
                try:
                    cached_resp = SearchResponse.model_validate_json(db_cached)
                    if cached_resp.results and len(cached_resp.results) > 0 and cached_resp.status != "all_failed":
                        logger.info(f"[SearchRouter] DB cache hit for '{query}' (canonical_key={cache_key})")
                        await self.cache.set(cache_key, cached_resp, ttl_seconds=900)
                        return self._post_process_response(
                            cached_resp.model_copy(deep=True), intent, min_deal_score, sort_by, int((time.perf_counter() - start_time) * 1000)
                        )
                except Exception:
                    pass

        async def _try_stale_fallback():
            mem_stale = await self.cache.get_stale(cache_key)
            if mem_stale and getattr(mem_stale, "results", None) and len(mem_stale.results) > 0:
                logger.info(f"[SearchRouter] Returning in-memory stale cache for '{query}'")
                stale_copy = mem_stale.model_copy(deep=True)
                stale_copy.status = "stale"
                stale_copy.warnings = list(set((stale_copy.warnings or []) + [
                    "Retailers temporarily busy/rate-limited — displaying cached verified deals."
                ]))
                return stale_copy
            try:
                from datetime import timedelta
                from .. import db as db_module
                db_stale = db_module.cache_get(cache_key, timedelta(hours=24))
                if db_stale:
                    parsed_stale = SearchResponse.model_validate_json(db_stale)
                    if parsed_stale.results and len(parsed_stale.results) > 0:
                        logger.info(f"[SearchRouter] Returning DB stale cache for '{query}'")
                        parsed_stale.status = "stale"
                        parsed_stale.warnings = list(set((parsed_stale.warnings or []) + [
                            "Retailers temporarily busy/rate-limited — displaying cached verified deals."
                        ]))
                        return parsed_stale
            except Exception:
                pass
            return None

        # Clean search terms for scrapers (singular for tech categories, e.g. "laptop" or "mobile phone")
        if primary_cat in ("mobiles", "smartphones", "laptops", "tablets", "smartwatches", "audio") and pq.generated_store_queries:
            clean_search_query = pq.generated_store_queries[0]
        else:
            clean_search_query = pq.clean_query or (pq.generated_store_queries[0] if pq.generated_store_queries else query)

        logger.info(
            f"[SearchRouter] Routing '{query}' (clean='{clean_search_query}') -> Intent={intent.intent_type.value}, "
            f"Category={primary_cat}/{sub_cat}"
        )

        # 6. Execute Scrapers through Single-Flight Deduplicator
        coalesce_key = f"{cache_key}:{primary_cat}"

        async def _execute_search_job() -> SearchResponse:
            from .. import db as db_module
            from ..services.dataset_search import dataset_search_service

            # Priority 1: Query local dataset catalog (10,000+ verified products, < 15ms)
            ds_data = dataset_search_service.search(
                query=clean_search_query or query,
                parsed_intent=pq,
                category=category or primary_cat,
                subcategory=subcategory or sub_cat,
                min_price=min_price,
                max_price=max_price,
                brand=brand or pq.brand,
                min_deal_score=min_deal_score,
                limit=35,
            )
            dataset_results: List[VariantResult] = ds_data.get("results", [])
            dataset_products: List[UnifiedProductItem] = ds_data.get("products", [])

            # Step 3 Decoupling: Local catalog search executes first and NEVER blocks on live scrapers
            # When custom adapters are injected, bypass local dataset to allow direct adapter testing
            if dataset_results and self.adapters is None:
                logger.info(
                    f"[SearchRouter] Found {len(dataset_results)} catalog products for '{query}' in local catalog; returning immediately."
                )
                resp = SearchResponse(
                    query=query,
                    status="success",
                    search_time_ms=0,
                    stores_compared=max(1, len({o.offer.store_id for r in dataset_results for o in r.all_offers if o.offer})),
                    products=list(dataset_products),
                    total_matches=len(dataset_results),
                    results=list(dataset_results),
                    sources_checked=1,
                    sources_successful=1,
                    source_errors=[],
                    source_results=[],
                    warnings=["Displaying verified products from imported catalog; live retailer updates queued."],
                    parsed_intent=pq,
                )
            else:
                # Fallback to live adapters when local dataset catalog has 0 matches (or custom adapters injected)
                all_adapters = self.adapters if self.adapters is not None else real_adapters()
                targeted_adapters = strategy.filter_adapters(all_adapters)
                from ..services.circuit_breaker_manager import circuit_breaker_manager
                healthy_adapters = [a for a in targeted_adapters if circuit_breaker_manager.can_execute(a.store_id)]
                live_resp: Optional[SearchResponse] = None
                if healthy_adapters:
                    if strategy.has_staged_search():
                        t1_adapters = strategy.get_tier_adapters(healthy_adapters, 1)
                        t2_adapters = strategy.get_tier_adapters(healthy_adapters, 2)
                        t1_resp = None
                        if t1_adapters:
                            try:
                                t1_resp = await asyncio.wait_for(
                                    run_search(clean_search_query or query, t1_adapters, use_cache=False, intent=pq),
                                    timeout=3.0,
                                )
                            except Exception as e:
                                logger.warning(f"[SearchRouter] Tier 1 scrapers exception: {e}")

                        t1_results = t1_resp.results if t1_resp else []
                        if t1_resp and strategy.is_tier_1_sufficient(t1_results, pq):
                            live_resp = t1_resp
                        else:
                            if t2_adapters:
                                try:
                                    t2_resp = await asyncio.wait_for(
                                        run_search(clean_search_query or query, t2_adapters, use_cache=False, intent=pq),
                                        timeout=3.0,
                                    )
                                    if t1_resp:
                                        existing_vkeys = {r.variant_key for r in t1_resp.results}
                                        for r in t2_resp.results:
                                            if r.variant_key not in existing_vkeys:
                                                t1_resp.results.append(r)
                                                existing_vkeys.add(r.variant_key)
                                            else:
                                                for vr in t1_resp.results:
                                                    if vr.variant_key == r.variant_key:
                                                        vr.all_offers.extend(r.all_offers)
                                                        if r.best_offer and (not vr.best_offer or r.best_offer.offer.final_price < vr.best_offer.offer.final_price):
                                                            vr.best_offer = r.best_offer
                                                        break
                                        prod_vkeys = {p.variant_key for p in t1_resp.products}
                                        for p in t2_resp.products:
                                            if p.variant_key not in prod_vkeys:
                                                t1_resp.products.append(p)
                                                prod_vkeys.add(p.variant_key)
                                        t1_resp.source_results.extend(t2_resp.source_results)
                                        t1_resp.source_errors.extend(t2_resp.source_errors)
                                        t1_resp.stores_compared += t2_resp.stores_compared
                                        t1_resp.sources_checked += t2_resp.sources_checked
                                        t1_resp.sources_successful += t2_resp.sources_successful
                                        live_resp = t1_resp
                                    else:
                                        live_resp = t2_resp
                                except Exception as e:
                                    logger.warning(f"[SearchRouter] Tier 2 scrapers exception: {e}")
                                    live_resp = t1_resp
                            else:
                                live_resp = t1_resp
                    else:
                        try:
                            live_resp = await asyncio.wait_for(
                                run_search(clean_search_query or query, healthy_adapters, use_cache=False, intent=pq),
                                timeout=3.0,
                            )
                        except Exception as e:
                            logger.warning(f"[SearchRouter] Live retailer scrapers encountered exception: {e}")

                if live_resp is not None and live_resp.results:
                    resp = live_resp
                elif dataset_results:
                    # Scrapers failed, timed out, or rate limited — fall back seamlessly to local dataset catalog
                    resp = SearchResponse(
                        query=query,
                        status="partial" if live_resp and (live_resp.source_errors or live_resp.source_results) else "success",
                        search_time_ms=live_resp.search_time_ms if live_resp else 0,
                        stores_compared=max(1, len({o.offer.store_id for r in dataset_results for o in r.all_offers if o.offer})),
                        products=list(dataset_products),
                        total_matches=len(dataset_results),
                        results=list(dataset_results),
                        sources_checked=live_resp.sources_checked if live_resp else len(targeted_adapters),
                        sources_successful=live_resp.sources_successful if live_resp else 0,
                        source_errors=live_resp.source_errors if live_resp else [],
                        source_results=live_resp.source_results if live_resp else [],
                        warnings=list(set((live_resp.warnings if live_resp else []) + ["Retailers temporarily busy/rate-limited — displaying verified deals from catalog."])),
                        parsed_intent=pq,
                    )
                elif live_resp is not None:
                    resp = live_resp
                else:
                    resp = SearchResponse(
                        query=query,
                        status="no_results",
                        search_time_ms=0,
                        stores_compared=0,
                        products=[],
                        total_matches=0,
                        results=[],
                        sources_checked=len(targeted_adapters),
                        sources_successful=0,
                        source_errors=[f"{a.store_id}: temporarily paused or no matching items" for a in targeted_adapters],
                        source_results=[],
                        warnings=["No matching products found in catalog or active stores."],
                        parsed_intent=pq,
                    )

            # Strategy-specific attribute extraction and facet annotation
            extracted_attrs = strategy.extract_attributes(clean_search_query)
            if extracted_attrs and resp.parsed_intent:
                resp.parsed_intent.required_specs.update(extracted_attrs)

            resp.parsed_intent = pq

            # Strategy-specific result ranking
            resp.results = strategy.rank_results(resp.results, intent)
            resp.total_matches = len(resp.results)
            if resp.products:
                prod_map = {p.variant_key: p for p in resp.products}
                resp.products = [prod_map[r.variant_key] for r in resp.results if r.variant_key in prod_map]
                missing = [r for r in resp.results if r.variant_key not in prod_map]
                if missing:
                    resp.products.extend(_build_unified_products(missing))
            else:
                resp.products = _build_unified_products(resp.results)

            # Store in both in-memory LRU cache and persistent DB cache
            await self.cache.set(cache_key, resp, ttl_seconds=900)
            try:
                db_module.cache_set(cache_key, resp.model_dump_json())
            except Exception:
                pass
            return resp

        # Coalesce concurrent identical executions with hard global deadline
        try:
            response: SearchResponse = await asyncio.wait_for(
                self.coalescer.execute(coalesce_key, _execute_search_job),
                timeout=16.0,
            )
        except asyncio.TimeoutError:
            logger.warning("[SearchRouter] Global search deadline (16s) reached for query '%s'", query)
            stale_resp = await _try_stale_fallback()
            if stale_resp:
                return self._post_process_response(stale_resp, intent, min_deal_score, sort_by, int((time.perf_counter() - start_time) * 1000))
            response = SearchResponse(
                query=query,
                status="timeout",
                search_time_ms=int((time.perf_counter() - start_time) * 1000),
                stores_compared=0,
                products=[],
                total_matches=0,
                results=[],
                sources_checked=1,
                sources_successful=0,
                parsed_intent=pq,
                warnings=["Search timed out waiting for stores to respond."],
            )
        except asyncio.CancelledError:
            logger.info("[SearchRouter] Search cancelled for query '%s'", query)
            raise
        except Exception as exc:
            logger.warning("[SearchRouter] Upstream error searching '%s': %s", query, exc)
            stale_resp = await _try_stale_fallback()
            if stale_resp:
                return self._post_process_response(stale_resp, intent, min_deal_score, sort_by, int((time.perf_counter() - start_time) * 1000))
            raise

        # 6. Apply post-filters and return
        elapsed_ms = int((time.perf_counter() - start_time) * 1000)
        return self._post_process_response(response, intent, min_deal_score, sort_by, elapsed_ms)

    def _post_process_response(
        self,
        response: SearchResponse,
        intent: QueryIntent,
        min_deal_score: Optional[float],
        sort_by: str,
        elapsed_ms: int,
    ) -> SearchResponse:
        """
        Apply budget, brand, min_deal_score filters and sorting on results.
        """
        results = list(response.results)

        def _get_price(r: VariantResult) -> float:
            best = getattr(r, "best_offer", None)
            offer = getattr(best, "offer", None)
            return float(getattr(offer, "final_price", 0.0) or 0.0)

        def _get_brand(r: VariantResult) -> str:
            specs = getattr(r, "specs", None)
            return str(getattr(specs, "brand", "") or "").lower()

        def _get_deal_score(r: VariantResult) -> float:
            best = getattr(r, "best_offer", None)
            hbpr = getattr(best, "hbpr_score", None) or getattr(r, "hbpr_score", None)
            if hbpr is not None:
                return float(hbpr)
            score = getattr(best, "deal_score", None)
            return float(score) if score is not None else -1.0

        def _get_checked_at(r: VariantResult):
            best = getattr(r, "best_offer", None)
            offer = getattr(best, "offer", None)
            return getattr(offer, "checked_at", None) or datetime.min.replace(tzinfo=timezone.utc)

        if intent.min_price is not None:
            results = [r for r in results if _get_price(r) >= intent.min_price]
        if intent.max_price is not None:
            results = [r for r in results if _get_price(r) <= intent.max_price]
        if intent.brand:
            results = [r for r in results if _get_brand(r) == intent.brand.lower()]
        if min_deal_score is not None:
            results = [r for r in results if _get_deal_score(r) >= min_deal_score]

        # Sorting
        if sort_by == "price_asc":
            results = sorted(results, key=_get_price)
        elif sort_by == "freshness_desc":
            results = sorted(results, key=_get_checked_at, reverse=True)
        else:  # deal_score_desc
            results = sorted(results, key=_get_deal_score, reverse=True)

        # For EXACT_PRODUCT intent with exact SKU or URL, top result is isolated
        top_res = results[0] if results else None

        # Build unified products efficiently (reuse existing if present)
        if response.products:
            prod_map = {p.variant_key: p for p in response.products}
            products = [prod_map[r.variant_key] for r in results if r.variant_key in prod_map]
            missing_results = [r for r in results if r.variant_key not in prod_map]
            if missing_results:
                products.extend(_build_unified_products(missing_results))
        else:
            products = _build_unified_products(results) if results else []

        best_price = min((p.price for p in products), default=None)
        stores_compared = len({so.store_id for p in products for so in p.all_store_offers}) if products else 0
        if stores_compared == 0 and products:
            stores_compared = len({p.store for p in products if p.store}) or 1

        status_val = response.status
        if status_val != "timeout":
            if results:
                status_val = "partial" if (response.sources_checked > 0 and response.sources_successful < response.sources_checked) else "success"
            elif response.sources_checked > 0 and response.sources_successful == 0:
                status_val = "all_failed"
            else:
                status_val = "no_results"

        warnings = list(response.warnings)
        if (response.source_errors or response.sources_successful < response.sources_checked) and results and not any("catalog" in w.lower() for w in warnings):
            warnings.insert(0, "Live retail stores are temporarily rate-limited; displaying verified products from imported catalog.")

        # Create enriched clone
        enriched = response.model_copy(
            update={
                "status": status_val,
                "results": results,
                "total_matches": len(results),
                "products": products,
                "top_result": top_res if intent.intent_type == QueryIntentType.EXACT_PRODUCT else response.top_result,
                "best_price": best_price,
                "stores_compared": stores_compared or response.stores_compared,
                "search_time_ms": elapsed_ms,
                "warnings": warnings,
            }
        )

        return enriched


# Global search router singleton
search_router = SearchRouter()
