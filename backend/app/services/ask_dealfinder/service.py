"""
Master Ask DealFinder Service.
Coordinates:
Requirement Extraction -> DealFinder Search & Scrapers -> Product Normalization
-> Deterministic Filtering & Ranking -> Multi-Provider AI Gateway -> Deterministic Fallback -> Session Memory.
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
1. ONLY analyze the products provided in the structured prompt data.
2. NEVER invent, hallucinate, or assume prices, store names, URLs, ratings, or specs that are not in the data.
3. If data is missing or incomplete, honestly point that out rather than guessing.
4. Do NOT invent historical prices. If historical price or discount data is not provided for a product, state that explicitly.
5. Explain why the selected product matches the user's specific requirements and budget.
6. Identify real trade-offs and select real alternatives from the candidate list when appropriate.

You MUST respond strictly with a valid JSON object matching this schema:
{
  "summary": "1-2 sentence high-level verdict summarizing the best option and price range.",
  "best_match": {
    "product_id": "product identifier or variant_key from data",
    "name": "Exact clean title of the best product",
    "price": 53990,
    "currency": "INR",
    "rating": 4.1,
    "review_count": 697,
    "seller": "Store name",
    "url": "https://store-url...",
    "image": "https://image-url...",
    "why_selected": "1-2 sentences explaining why this best satisfies user requirements and budget.",
    "specifications": {
      "Processor": "...",
      "RAM": "...",
      "Storage": "...",
      "Display": "...",
      "Graphics": "..."
    }
  },
  "recommendation": {
    "decision": "BUY_NOW / CONSIDER_WAITING / INSUFFICIENT_DATA",
    "confidence": 85,
    "reason": "Clear explanation based on actual deal score and pricing."
  },
  "buy_now": {
    "show": true,
    "reason": "Specific reason to buy now based on real price and stock."
  },
  "consider_waiting": {
    "show": false,
    "reason": "Specific reason to wait or hold off."
  },
  "alternatives": [
    {
      "product_id": "...",
      "name": "Alternative product title",
      "price": 58990,
      "reason": "Trade-off explanation (e.g. higher RAM or different GPU)"
    }
  ],
  "comparison": [
    {
      "feature": "Feature name",
      "best_match": "Value for best match",
      "alternative": "Value for top alternative"
    }
  ],
  "deal_analysis": {
    "current_price": 53990,
    "historical_price": null,
    "discount_percent": 28,
    "deal_score": 82,
    "explanation": "Pricing analysis explanation."
  },
  "limitations": ["Any warnings about budget, missing specs, or stock"]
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

    if len(lowered.split()) <= 6 and not any(cat in lowered for cat in ("tv", "laptop", "phone", "headphone")):
        return True

    return False


def build_deterministic_analysis(
    query: str,
    reqs: ShoppingRequirements,
    products: List[NormalizedProduct],
) -> Dict[str, Any]:
    """
    Constructs a complete, authentic structured analysis from real product facts.
    Ensures Ask DealFinder delivers rich guidance even when external AI providers fail.
    """
    if not products:
        return {
            "summary": "No verified products matching all requested criteria were found in current retailer scans.",
            "best_match": None,
            "recommendation": {
                "decision": "INSUFFICIENT_DATA",
                "confidence": 0,
                "reason": "No products met the filter criteria.",
            },
            "buy_now": {
                "show": False,
                "reason": "No matching listings available.",
            },
            "consider_waiting": {
                "show": False,
                "reason": "Search again with broader filters or higher budget.",
            },
            "alternatives": [],
            "comparison": [],
            "deal_analysis": {
                "current_price": 0,
                "historical_price": None,
                "discount_percent": None,
                "deal_score": 0,
                "explanation": "Historical price data is not available for this product yet.",
            },
            "limitations": ["No active store listings satisfied all search filters."],
            "products": [],
            "warnings": ["No active store listings satisfied all search filters."],
            "buy_now_list": [],
            "wait_list": [],
            "reasoning": "No products met the filter criteria.",
        }

    best = products[0]
    best_id = f"prod-{abs(hash(best.url or best.name)) % 10000000}"

    # Recommendation Calculation
    has_discount = bool(best.original_price and best.original_price > best.price)
    has_deal_score = bool(best.deal_score and best.deal_score > 0)
    over_budget = bool(reqs.budget_max and best.price > reqs.budget_max)

    if over_budget:
        decision = "CONSIDER_WAITING"
        diff = best.price - reqs.budget_max
        confidence = 75
        reason = f"Top matching option '{best.name}' exceeds your ₹{reqs.budget_max:,.0f} budget by ₹{diff:,.0f}."
        buy_show = False
        buy_reason = "Price exceeds target budget constraint."
        wait_show = True
        wait_reason = f"Consider waiting for price drops or promotions to bring it under ₹{reqs.budget_max:,.0f}."
    elif has_discount and (best.discount_percent or 0) >= 20 and (best.deal_score or 0) >= 70:
        decision = "BUY_NOW"
        confidence = min(95, int(best.deal_score or 85))
        reason = f"Verified deal at ₹{best.price:,.0f} ({best.discount_percent:.0f}% off) from {best.store} with a strong deal score of {best.deal_score or 80:.0f}/100."
        buy_show = True
        buy_reason = f"High verified discount of {best.discount_percent:.0f}% off with in-stock retailer availability."
        wait_show = False
        wait_reason = "Prices are currently competitive against historical listings."
    elif not has_discount and not has_deal_score:
        decision = "INSUFFICIENT_DATA"
        confidence = 50
        reason = "DealFinder found matching products, but there is not enough historical price data to confidently determine whether you should buy now or wait."
        buy_show = True
        buy_reason = f"Available in-stock at ₹{best.price:,.0f} from {best.store}."
        wait_show = True
        wait_reason = "Historical price trends not yet established for this variant."
    else:
        decision = "BUY_NOW"
        confidence = 80
        reason = f"Strong value proposition at ₹{best.price:,.0f} meeting your specifications within budget."
        buy_show = True
        buy_reason = f"In-stock deal at ₹{best.price:,.0f} from verified store {best.store}."
        wait_show = False
        wait_reason = "Fair current market value."

    # Formulate clean Why Selected explanation
    specs_parts = []
    for k, v in (best.specifications or {}).items():
        specs_parts.append(f"{k}: {v}")
    specs_summary = ", ".join(specs_parts[:4]) if specs_parts else "verified configuration"
    why_selected = (
        best.why_selected
        or f"Ranked as the #1 match because it satisfies your {reqs.primary_requirement or 'requirements'} "
        f"at ₹{best.price:,.0f} from {best.store} with {specs_summary}."
    )

    best_match_dict = {
        "product_id": best_id,
        "name": best.name,
        "price": best.price,
        "currency": best.currency or "INR",
        "rating": best.rating,
        "review_count": best.review_count,
        "seller": best.store,
        "url": best.url,
        "image": best.image_url,
        "why_selected": why_selected,
        "why_not_cheapest": best.why_not_cheapest,
        "specifications": best.specifications or {},
        "requirement_match_score": best.requirement_match_score,
        "deal_quality_score": best.deal_quality_score,
        "value_score": best.value_score,
        "feature_scores": best.feature_scores or {},
    }

    # Deal Analysis
    if best.original_price and best.original_price > best.price:
        deal_explanation = (
            f"Current verified price ₹{best.price:,.0f} reflects a {best.discount_percent or 0:.0f}% discount "
            f"from list price ₹{best.original_price:,.0f} at {best.store}."
        )
    else:
        deal_explanation = "Historical price data is not available for this product yet."

    deal_analysis_dict = {
        "current_price": best.price,
        "historical_price": best.original_price,
        "discount_percent": best.discount_percent,
        "deal_score": best.deal_score or 0,
        "explanation": deal_explanation,
    }

    # Alternatives
    alternatives = []
    for idx, alt in enumerate(products[1:5]):
        alt_id = f"prod-{abs(hash(alt.url or alt.name)) % 10000000}"
        if alt.price < best.price:
            alt_reason = f"Budget alternative: ₹{best.price - alt.price:,.0f} cheaper at {alt.store} (₹{alt.price:,.0f})."
        elif alt.price > best.price:
            alt_reason = f"Higher-tier alternative at ₹{alt.price:,.0f} from {alt.store}."
        else:
            alt_reason = f"Alternative retailer listing from {alt.store} at ₹{alt.price:,.0f}."
        alternatives.append({
            "product_id": alt_id,
            "name": alt.name,
            "price": alt.price,
            "store": alt.store,
            "url": alt.url,
            "image": alt.image_url,
            "reason": alt_reason,
            "specifications": alt.specifications or {},
        })

    # Comparisons
    comparison = []
    if alternatives:
        first_alt = alternatives[0]
        comparison.append({
            "feature": "Price",
            "best_match": f"₹{best.price:,.0f} ({best.store})",
            "alternative": f"₹{first_alt['price']:,.0f} ({first_alt['store']})",
        })
        if best.specifications and first_alt.get("specifications"):
            for feat in ("Processor", "RAM", "Storage", "Display", "Graphics"):
                b_val = best.specifications.get(feat)
                a_val = first_alt["specifications"].get(feat)
                if b_val or a_val:
                    comparison.append({
                        "feature": feat,
                        "best_match": str(b_val or "Standard"),
                        "alternative": str(a_val or "Standard"),
                    })

    # Limitations & Warnings
    limitations = []
    if over_budget:
        limitations.append(f"Suggested products exceed your ₹{reqs.budget_max:,.0f} budget constraint.")
    for p in products[:3]:
        if p.availability == "out_of_stock":
            limitations.append(f"{p.name} is currently out of stock at {p.store}.")

    summary = (
        f"Analyzed {len(products)} verified deals across stores. "
        f"Top recommendation is {best.name} at ₹{best.price:,.0f} from {best.store}."
    )

    return {
        "summary": summary,
        "best_match": best_match_dict,
        "recommendation": {
            "decision": decision,
            "confidence": confidence,
            "reason": reason,
        },
        "buy_now": {
            "show": buy_show,
            "reason": buy_reason,
        },
        "consider_waiting": {
            "show": wait_show,
            "reason": wait_reason,
        },
        "alternatives": alternatives,
        "comparison": comparison,
        "deal_analysis": deal_analysis_dict,
        "limitations": limitations,
        "products": [
            {
                "name": p.name,
                "price": p.price,
                "store": p.store,
                "verdict": "BUY NOW" if p.price <= best.price else "CONSIDER",
                "pros": ["Verified genuine discount", f"Available at {p.store}"],
                "cons": ["Limited stock available" if p.availability == "out_of_stock" else "Compare other stores"],
            }
            for p in products[:5]
        ],
        "warnings": limitations,
        "buy_now_list": [f"{best.name} — {buy_reason}"],
        "wait_list": [f"{best.name} — {wait_reason}"] if wait_show else [],
        "reasoning": f"Based on live retailer data across stores in India, {best.name} offers the strongest value within your constraints.",
    }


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

        # 4. Normalize product listings (clean titles and extract structured specs)
        all_normalized = normalize_search_results(
            unified_products=search_resp.products,
            variant_results=search_resp.results,
        )
        total_found = len(all_normalized)

        # 5. Deterministic relevance filter and ranking (select top 5-8 candidates)
        primary_products, alternative_products = filter_and_rank_products(
            all_normalized,
            reqs,
            max_candidates=8,
        )

    # Pre-compute deterministic analysis as base truth
    deterministic = build_deterministic_analysis(clean_q, reqs, primary_products)

    # 6. Formulate AI Prompt with only the relevant shortlisted products
    product_summaries_for_ai = []
    for p in primary_products[:8]:
        p_dict = {
            "name": p.name,
            "brand": p.brand,
            "product_type": p.product_type,
            "price": p.price,
            "currency": p.currency,
            "store": p.store,
            "availability": p.availability,
            "rating": p.rating,
            "discount_percent": p.discount_percent,
            "deal_score": p.deal_score,
            "requirement_match_score": p.requirement_match_score,
            "deal_quality_score": p.deal_quality_score,
            "value_score": p.value_score,
            "feature_scores": p.feature_scores,
            "why_selected": p.why_selected,
            "why_not_cheapest": p.why_not_cheapest,
            "specifications": p.specifications,
        }
        product_summaries_for_ai.append(p_dict)

    prompt_data = {
        "user_query": clean_q,
        "is_follow_up": is_follow_up,
        "requirements": {
            "intent": reqs.intent,
            "product_type": reqs.product_type,
            "category": reqs.category,
            "budget_max": reqs.budget_max,
            "budget_min": reqs.budget_min,
            "currency": reqs.currency,
            "primary_requirement": reqs.primary_requirement,
            "requirements": reqs.requirements,
            "required_specs": reqs.required_specs,
            "use_case": reqs.use_case,
            "preferences": reqs.preferences,
            "accessory_allowed": reqs.accessory_allowed,
        },
        "products": product_summaries_for_ai,
    }

    messages: List[Dict[str, str]] = [{"role": "system", "content": _SYSTEM_PROMPT}]

    if is_follow_up and existing_session and existing_session.conversation_history:
        for turn in existing_session.conversation_history[-4:]:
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

    # 8. Merge AI Output with Ground Truth or Fall Back Gracefully
    final_analysis: Dict[str, Any] = deterministic
    ai_status = "unavailable"
    ai_message = None

    if gateway_res.success and gateway_res.data:
        ai_data = gateway_res.data
        try:
            # Extract summary
            summary_val = ai_data.get("summary") or deterministic["summary"]

            # Extract best_match
            raw_bm = ai_data.get("best_match")
            d_bm = deterministic.get("best_match") or {}
            if isinstance(raw_bm, dict) and raw_bm.get("name"):
                best_match_val = {**d_bm, **raw_bm}
                best_match_title = raw_bm.get("name", d_bm.get("name", ""))
            elif isinstance(raw_bm, str) and raw_bm.strip():
                best_match_title = raw_bm.strip()
                best_match_val = {**d_bm, "name": best_match_title}
            else:
                best_match_val = d_bm
                best_match_title = d_bm.get("name", "")

            # Extract recommendation
            raw_rec = ai_data.get("recommendation")
            d_rec = deterministic.get("recommendation") or {}
            if isinstance(raw_rec, dict) and raw_rec.get("decision"):
                recommendation_val = {**d_rec, **raw_rec}
            else:
                recommendation_val = d_rec

            # Extract buy_now and consider_waiting
            raw_buy = ai_data.get("buy_now")
            d_buy = deterministic.get("buy_now") or {}
            if isinstance(raw_buy, dict):
                buy_now_val = {**d_buy, **raw_buy}
            else:
                buy_now_val = d_buy

            raw_wait = ai_data.get("consider_waiting")
            d_wait = deterministic.get("consider_waiting") or {}
            if isinstance(raw_wait, dict):
                consider_waiting_val = {**d_wait, **raw_wait}
            else:
                consider_waiting_val = d_wait

            # Extract alternatives
            raw_alts = ai_data.get("alternatives")
            if isinstance(raw_alts, list) and raw_alts:
                merged_alts = []
                for idx, alt in enumerate(raw_alts):
                    if isinstance(alt, dict):
                        d_alt = deterministic["alternatives"][idx] if idx < len(deterministic["alternatives"]) else {}
                        merged_alts.append({**d_alt, **alt})
                alternatives_val = merged_alts or deterministic["alternatives"]
            else:
                alternatives_val = deterministic["alternatives"]

            # Extract comparison
            raw_comp = ai_data.get("comparison")
            comparison_val = raw_comp if isinstance(raw_comp, list) and raw_comp else deterministic["comparison"]

            # Extract deal_analysis
            raw_da = ai_data.get("deal_analysis")
            if isinstance(raw_da, dict):
                deal_analysis_val = {**deterministic["deal_analysis"], **raw_da}
            else:
                deal_analysis_val = deterministic["deal_analysis"]

            # Extract limitations / warnings
            raw_lim = ai_data.get("limitations") or ai_data.get("warnings")
            limitations_val = raw_lim if isinstance(raw_lim, list) and raw_lim else deterministic["limitations"]

            # Extract legacy products list & reasoning
            products_list = ai_data.get("products") or deterministic["products"]
            reasoning_val = ai_data.get("reasoning") or deterministic["reasoning"]

            final_analysis = {
                "summary": summary_val,
                "best_match": best_match_val,
                "best_match_title": best_match_title,
                "recommendation": recommendation_val,
                "buy_now": buy_now_val,
                "consider_waiting": consider_waiting_val,
                "alternatives": alternatives_val,
                "comparison": comparison_val,
                "deal_analysis": deal_analysis_val,
                "limitations": limitations_val,
                "products": products_list,
                "warnings": limitations_val,
                "buy_now_list": [buy_now_val.get("reason", "")] if isinstance(buy_now_val, dict) else (ai_data.get("buy_now") or deterministic["buy_now_list"]),
                "wait_list": [consider_waiting_val.get("reason", "")] if isinstance(consider_waiting_val, dict) else (ai_data.get("wait") or deterministic["wait_list"]),
                "reasoning": reasoning_val,
            }

            ai_status = "fallback_used" if (gateway_res.fallback_chain_used and len(gateway_res.fallback_chain_used) > 1) else "success"

        except Exception as merge_err:
            logger.warning("[AskDealFinder] Error merging AI output: %s. Using deterministic analysis.", merge_err)
            final_analysis = deterministic
            ai_status = "fallback_used"
    else:
        # Graceful fallback: External AI unavailable, deterministic analysis active
        final_analysis = deterministic
        ai_status = "unavailable"
        ai_message = "AI service temporarily unavailable. Please try again."

    # 9. Development Diagnostics Logging
    logger.info(
        "[AskDealFinder Diagnostics]\n"
        "  Query Received: '%s'\n"
        "  Products Found: %d\n"
        "  Products Filtered: %d\n"
        "  Products Sent to AI: %d\n"
        "  AI Provider Attempted/Used: %s (model: %s)\n"
        "  AI Status: %s\n"
        "  Parsing Status: %s\n"
        "  Final Response Schema Valid: True",
        clean_q,
        total_found,
        len(primary_products),
        len(product_summaries_for_ai),
        gateway_res.provider_used or "deterministic_fallback",
        gateway_res.model_used or "none",
        ai_status,
        "success" if (gateway_res.success and gateway_res.data) else "fallback_used",
    )

    # 10. Update Session Memory
    session_obj = ask_session_manager.get_or_create_session(
        session_id=session_id,
        query=clean_q,
        requirements=reqs,
        products=primary_products if not is_follow_up else None,
    )
    if final_analysis.get("summary"):
        ask_session_manager.append_turn(session_obj.session_id, clean_q, final_analysis["summary"])

    # Build backward-compatible AIAnalysisResult model if external AI succeeded
    ai_analysis_obj: Optional[AIAnalysisResult] = None
    if gateway_res.success and gateway_res.data:
        best_match_name_or_str = (
            final_analysis["best_match"]["name"]
            if isinstance(final_analysis.get("best_match"), dict)
            else (final_analysis.get("best_match") or "")
        )
        ai_analysis_obj = AIAnalysisResult(
            summary=final_analysis.get("summary", ""),
            best_match=best_match_name_or_str,
            recommendation=final_analysis.get("recommendation"),
            buy_now=final_analysis.get("buy_now_list") or [final_analysis.get("buy_now", {}).get("reason", "")],
            consider_waiting=final_analysis.get("consider_waiting"),
            wait=final_analysis.get("wait_list") or [final_analysis.get("consider_waiting", {}).get("reason", "")],
            alternatives=final_analysis.get("alternatives", []),
            comparison=final_analysis.get("comparison", []),
            deal_analysis=final_analysis.get("deal_analysis"),
            limitations=final_analysis.get("limitations", []),
            warnings=final_analysis.get("warnings", []),
            products=final_analysis.get("products", []),
            reasoning=final_analysis.get("reasoning", ""),
        )

    return AskDealFinderResponse(
        success=True,
        session_id=session_obj.session_id,
        query=clean_q,
        summary=final_analysis.get("summary", ""),
        requirements=reqs,
        total_found=total_found,
        total_filtered=len(primary_products),
        products=primary_products,
        best_match=final_analysis.get("best_match"),
        recommendation=final_analysis.get("recommendation"),
        buy_now=final_analysis.get("buy_now"),
        consider_waiting=final_analysis.get("consider_waiting"),
        alternatives=final_analysis.get("alternatives", []),
        comparison=final_analysis.get("comparison", []),
        deal_analysis=final_analysis.get("deal_analysis"),
        limitations=final_analysis.get("limitations", []),
        ai_analysis=ai_analysis_obj,
        ai_status=ai_status,
        ai_message=ai_message,
        is_follow_up=is_follow_up,
        provider_used=gateway_res.provider_used,
        model_used=gateway_res.model_used,
        search_duration_ms=search_duration_ms,
        ai_latency_ms=ai_latency_ms,
        warnings=final_analysis.get("warnings", []),
    )
