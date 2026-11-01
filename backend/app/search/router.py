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
        if use_cache:
            # Verify DB cache hasn't been cleared
            from datetime import timedelta
            from .. import db as db_module
            db_cached = db_module.cache_get(cache_key, timedelta(minutes=15))
            if db_cached:
                try:
                    cached_resp = SearchResponse.model_validate_json(db_cached)
                    logger.info(f"[SearchRouter] Cache hit for '{query}' (canonical_key={cache_key})")
                    return self._post_process_response(
                        cached_resp, intent, min_deal_score, sort_by, int((time.perf_counter() - start_time) * 1000)
                    )
                except Exception:
                    pass

        # 5. Filter Store Adapters based on Category Strategy
        all_adapters = self.adapters if self.adapters is not None else real_adapters()
        targeted_adapters = strategy.filter_adapters(all_adapters)

        # Clean search terms for scrapers (singular for tech categories, e.g. "laptop" or "mobile phone")
        if primary_cat in ("mobiles", "smartphones", "laptops", "tablets", "smartwatches", "audio") and pq.generated_store_queries:
            clean_search_query = pq.generated_store_queries[0]
        else:
            clean_search_query = pq.clean_query or (pq.generated_store_queries[0] if pq.generated_store_queries else query)

        logger.info(
            f"[SearchRouter] Routing '{query}' (clean='{clean_search_query}') -> Intent={intent.intent_type.value}, "
            f"Category={primary_cat}/{sub_cat}, Stores={[a.store_id for a in targeted_adapters]}"
        )

        # 6. Execute Scrapers through Single-Flight Deduplicator
        coalesce_key = f"{cache_key}:{':'.join(sorted(a.store_id for a in targeted_adapters))}"

        async def _execute_search_job() -> SearchResponse:
            from .. import db as db_module

            if strategy.has_staged_search():
                tier_1_adapters = strategy.get_tier_adapters(all_adapters, 1)
                tier_2_adapters = strategy.get_tier_adapters(all_adapters, 2)

                logger.info(
                    f"[SearchRouter] Staged search: Launching Stage 1 stores ({[a.store_id for a in tier_1_adapters]})"
                )
                try:
                    resp = await run_search(clean_search_query or query, tier_1_adapters, use_cache=False, intent=pq)
                except asyncio.CancelledError:
                    raise

                # Check if Stage 1 yields sufficient relevant results
                if strategy.is_tier_1_sufficient(resp.results, intent):
                    logger.info(
                        f"[SearchRouter] Stage 1 ({[a.store_id for a in tier_1_adapters]}) produced {len(resp.results)} quality results for '{query}'. Early terminating without calling Stage 2."
                    )
                else:
                    logger.info(
                        f"[SearchRouter] Stage 1 produced {len(resp.results)} results for '{query}'. Continuing to Stage 2 stores ({[a.store_id for a in tier_2_adapters]})."
                    )
                    try:
                        resp_tier_2 = await run_search(clean_search_query or query, tier_2_adapters, use_cache=False, intent=pq)
                    except asyncio.CancelledError:
                        raise

                    # Merge Stage 2 results with deduplication
                    existing_vkeys = {r.variant_key for r in resp.results}
                    for r2 in resp_tier_2.results:
                        if r2.variant_key not in existing_vkeys:
                            resp.results.append(r2)
                            existing_vkeys.add(r2.variant_key)
                        else:
                            for existing_r in resp.results:
                                if existing_r.variant_key == r2.variant_key:
                                    existing_r.all_offers.extend(r2.all_offers)
                                    existing_r.total_offers = len(existing_r.all_offers)
                                    break

                    resp.sources_checked += resp_tier_2.sources_checked
                    resp.sources_successful += resp_tier_2.sources_successful
                    resp.source_errors.extend(resp_tier_2.source_errors)
                    resp.source_results.extend(resp_tier_2.source_results)
                    resp.warnings.extend(resp_tier_2.warnings)
            else:
                # Execute all targeted store adapters concurrently in parallel
                try:
                    resp = await run_search(clean_search_query or query, targeted_adapters, use_cache=False, intent=pq)
                except asyncio.CancelledError:
                    raise

            # Strategy-specific attribute extraction and facet annotation
            extracted_attrs = strategy.extract_attributes(clean_search_query)
            if extracted_attrs and resp.parsed_intent:
                resp.parsed_intent.required_specs.update(extracted_attrs)

            resp.parsed_intent = pq

            # Strategy-specific result ranking
            resp.results = strategy.rank_results(resp.results, intent)
            resp.total_matches = len(resp.results)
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
            response = SearchResponse(
                query=query,
                status="timeout",
                search_time_ms=int((time.perf_counter() - start_time) * 1000),
                stores_compared=0,
                products=[],
                warnings=["Search timed out waiting for stores to respond."],
            )
        except asyncio.CancelledError:
            logger.info("[SearchRouter] Search cancelled for query '%s'", query)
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

        # Build unified products if needed
        products = _build_unified_products(results) if results else []
        filtered_keys = {r.variant_key for r in results}
        products = [p for p in products if p.variant_key in filtered_keys]

        best_price = min((p.price for p in products), default=None)
        stores_compared = len({so.store_id for p in products for so in p.all_store_offers}) if products else 0

        status_val = response.status
        if status_val != "timeout":
            if response.sources_checked > 0 and response.sources_successful == 0:
                status_val = "all_failed"
            elif results:
                status_val = "partial" if response.sources_successful < response.sources_checked else "success"
            else:
                status_val = "partial" if (response.sources_successful < response.sources_checked and response.sources_successful > 0) else "no_results"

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
            }
        )

        return enriched


# Global search router singleton
search_router = SearchRouter()
