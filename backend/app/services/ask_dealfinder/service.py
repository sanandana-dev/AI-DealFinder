"""
Master Ask DealFinder Service.
Coordinates:
Requirement Extraction -> DealFinder Search & Scrapers -> Product Normalization
-> Deterministic Filtering & Ranking -> Multi-Provider AI Gateway -> Session Memory.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional

from ...ai.gateway import ai_gateway
from ...orchestrator import run_search_with_fallback, run_search_with_fallback as _orchestrator_search_fallback
from ...search.router import search_router
from .extractor import extract_requirements
from .models import (
    AIAnalysisResult,
    AskDealFinderResponse,
    NormalizedProduct,
    ShoppingRequirements,
)
from .normalizer import normalize_search_results
from .ranker import filter_and_rank_products
from .session_manager import ask_session_manager

logger = logging.getLogger("dealfinder.services.ask_dealfinder")

_SYSTEM_PROMPT = """You are DealFinder's AI Shopping Intelligence Analyst.
Your goal is to provide honest, objective, data-backed buying guidance for e-commerce deals in India.

CRITICAL RULES:
1. ONLY analyze the products provided in the prompt.
2. NEVER invent, hallucinate, or assume prices, store names, URLs, ratings, or specs that are not in the data.
3. If data is missing or incomplete, honestly point that out rather than guessing.
4. Compare the products, explain trade-offs, highlight the best match for the user's specific use-case and budget, and give clear "Buy Now" vs "Wait" advice based on price and deal scores.

You MUST respond strictly with a valid JSON object with the following keys:
{
  "summary": "1-2 sentence high-level verdict summarizing the best option and price range.",
  "best_match": "Exact name of the single best product that satisfies requirements.",
  "products": [
    {
      "name": "Product title",
      "price": 57999,
      "store": "Amazon / Croma / Flipkart",
      "verdict": "BUY NOW / WAIT / FAIR VALUE",
      "pros": ["bullet 1", "bullet 2"],
      "cons": ["bullet 1"]
    }
  ],
  "alternatives": [
    {
      "name": "Alternative product title",
      "price": 62999,
      "store": "Store",
      "tradeoff": "Why this is an alternative (e.g. slightly higher price but better GPU)"
    }
  ],
  "warnings": ["Any warnings about stock, specs, or potential caveats"],
  "buy_now": ["Product name(s) worth buying immediately"],
  "wait": ["Product name(s) where buyer should wait or consider alternatives"],
  "reasoning": "Clear paragraph explaining the key differences, trade-offs, and why the best match was chosen."
}
"""


def _is_follow_up_query(query: str, session_products: List[NormalizedProduct]) -> bool:
    """Heuristic detecting whether query is a follow-up about existing products."""
    if not session_products:
        return False

    lowered = query.lower().strip()
    follow_up_patterns = [
        "which", "which one", "best battery", "battery life", "cheapest",
        "how about", "what about", "is there", "any of these", "compare",
        "difference between", "better", "display", "screen", "ram", "warranty",
        "weight", "color", "black", "blue", "grey", "silver"
    ]
    if any(p in lowered for p in follow_up_patterns) and len(lowered.split()) < 12:
        return True

    # If query is very short and references comparative terms
    if len(lowered.split()) <= 6 and not any(cat in lowered for cat in ("tv", "laptop", "phone", "headphone")):
        return True

    return False


async def ask_dealfinder(query: str, session_id: Optional[str] = None) -> AskDealFinderResponse:
    """
    Main entry point for Ask DealFinder natural-language shopping intelligence.
    """
    start_time = time.perf_counter()
    clean_q = (query or "").strip()

    # 1. Inspect existing session
    existing_session = ask_session_manager.get_session(session_id) if session_id else None
    is_follow_up = False
    reqs: ShoppingRequirements
    primary_products: List[NormalizedProduct] = []
    alternative_products: List[NormalizedProduct] = []
    total_found = 0

    if existing_session and existing_session.products and _is_follow_up_query(clean_q, existing_session.products):
        # Follow-up conversational turn: Reuse existing product dataset without re-scraping
        is_follow_up = True
        reqs = existing_session.requirements
        primary_products = existing_session.products
        total_found = len(primary_products)
        search_duration_ms = 0
        logger.info("[AskDealFinder] Follow-up query in session %s. Reusing %d cached products.", session_id, len(primary_products))
    else:
        # 2. Extract requirements from natural language query
        reqs = extract_requirements(clean_q)

        # 3. Query existing DealFinder search engine & scraper pipeline
        search_start = time.perf_counter()
        search_query = reqs.clean_search_query or clean_q

        is_custom_fallback = run_search_with_fallback is not _orchestrator_search_fallback

        if is_custom_fallback:
            search_resp = await run_search_with_fallback(search_query, use_cache=True)
            if (not search_resp.results and not search_resp.products) and search_query != clean_q:
                retry_resp = await run_search_with_fallback(clean_q, use_cache=True)
                if retry_resp.results or retry_resp.products:
                    search_resp = retry_resp
        else:
            try:
                search_resp = await search_router.route_and_search(
                    query=search_query,
                    max_price=reqs.budget_max,
                    min_price=reqs.budget_min,
                    use_cache=True,
                )
            except Exception as err:
                logger.warning("[AskDealFinder] search_router failed (%s), falling back to run_search_with_fallback", err)
                search_resp = await run_search_with_fallback(search_query, use_cache=True)

            # If zero matches came back with clean query, retry with raw query as safety net
            if (not search_resp.results and not search_resp.products) and search_query != clean_q:
                logger.debug("[AskDealFinder] No matches with clean query '%s', retrying with '%s'", search_query, clean_q)
                retry_resp = await run_search_with_fallback(clean_q, use_cache=True)
                if retry_resp.results or retry_resp.products:
                    search_resp = retry_resp

        search_duration_ms = int((time.perf_counter() - search_start) * 1000)

        # 4. Normalize product listings
        all_normalized = normalize_search_results(
            unified_products=search_resp.products,
            variant_results=search_resp.results,
        )
        total_found = len(all_normalized)

        # 5. Deterministic relevance filter and ranking
        primary_products, alternative_products = filter_and_rank_products(
            all_normalized,
            reqs,
            max_candidates=8,
        )

    # 6. Formulate AI Prompt
    # Prepare compact structured product summaries for LLM prompt
    product_summaries_for_ai = []
    for p in primary_products:
        p_dict = {
            "name": p.name,
            "brand": p.brand,
            "price": p.price,
            "currency": p.currency,
            "store": p.store,
            "availability": p.availability,
            "rating": p.rating,
            "discount_percent": p.discount_percent,
            "deal_score": p.deal_score,
            "specifications": p.specifications,
        }
        product_summaries_for_ai.append(p_dict)

    prompt_data = {
        "user_query": clean_q,
        "is_follow_up": is_follow_up,
        "requirements": {
            "category": reqs.category,
            "budget_max": reqs.budget_max,
            "budget_min": reqs.budget_min,
            "currency": reqs.currency,
            "required_specs": reqs.required_specs,
            "use_case": reqs.use_case,
            "preferences": reqs.preferences,
        },
        "products": product_summaries_for_ai,
    }

    messages: List[Dict[str, str]] = [{"role": "system", "content": _SYSTEM_PROMPT}]

    # Include conversation turns if this is a follow-up
    if is_follow_up and existing_session and existing_session.conversation_history:
        for turn in existing_session.conversation_history[-4:]:  # last 2 turns
            messages.append(turn)

    messages.append({
        "role": "user",
        "content": (
            f"User Shopping Request: '{clean_q}'\n\n"
            f"Structured Data:\n{json.dumps(prompt_data, indent=2)}\n\n"
            f"Analyze these products and return the requested JSON object."
        ),
    })

    # 7. Execute through Multi-Provider AI Gateway
    ai_start = time.perf_counter()
    gateway_res = await ai_gateway.execute_chat(
        messages=messages,
        temperature=0.2,
        response_format="json",
        query_context=clean_q,
        products_count=len(primary_products),
    )
    ai_latency_ms = int((time.perf_counter() - ai_start) * 1000)

    # 8. Assemble Analysis Result or Graceful Fallback
    ai_analysis: Optional[AIAnalysisResult] = None
    ai_status = "unavailable"
    ai_message = None

    if gateway_res.success and gateway_res.data:
        try:
            ai_analysis = AIAnalysisResult(
                summary=gateway_res.data.get("summary", ""),
                best_match=gateway_res.data.get("best_match", ""),
                products=gateway_res.data.get("products", []),
                alternatives=gateway_res.data.get("alternatives", []),
                warnings=gateway_res.data.get("warnings", []),
                buy_now=gateway_res.data.get("buy_now", []),
                wait=gateway_res.data.get("wait", []),
                reasoning=gateway_res.data.get("reasoning", ""),
            )
            ai_status = "fallback_used" if (gateway_res.fallback_chain_used and len(gateway_res.fallback_chain_used) > 1) else "success"
        except Exception as val_err:
            logger.warning("[AskDealFinder] AI JSON validation error: %s", val_err)
            ai_analysis = None
            ai_status = "unavailable"
            ai_message = "AI response format validation failed. You can still compare the verified deals below."
    else:
        ai_status = "unavailable"
        ai_message = (
            f"We found {len(primary_products)} matching products, but AI analysis is temporarily unavailable. "
            "You can still compare the products below."
        )

    # 9. Update Session Memory
    session_obj = ask_session_manager.get_or_create_session(
        session_id=session_id,
        query=clean_q,
        requirements=reqs,
        products=primary_products if not is_follow_up else None,
    )
    if ai_analysis and ai_analysis.summary:
        ask_session_manager.append_turn(session_obj.session_id, clean_q, ai_analysis.summary)

    # 10. Assemble Warnings
    warnings = []
    if not primary_products:
        warnings.append("No stores currently offer products matching all requested criteria.")
    elif reqs.budget_max and any(p.price > reqs.budget_max for p in primary_products):
        warnings.append(f"Some suggested products slightly exceed your ₹{reqs.budget_max:,.0f} budget.")

    return AskDealFinderResponse(
        session_id=session_obj.session_id,
        query=clean_q,
        requirements=reqs,
        total_found=total_found,
        total_filtered=len(primary_products),
        products=primary_products,
        ai_analysis=ai_analysis,
        ai_status=ai_status,
        ai_message=ai_message,
        is_follow_up=is_follow_up,
        provider_used=gateway_res.provider_used,
        model_used=gateway_res.model_used,
        search_duration_ms=search_duration_ms,
        ai_latency_ms=ai_latency_ms,
        warnings=warnings,
    )
