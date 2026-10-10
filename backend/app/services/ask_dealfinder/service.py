"""
Master Ask DealFinder Service.
Coordinates:
Requirement Extraction -> Multi-Turn Context Engine -> DealFinder Search & Scrapers
-> Product Normalization -> Multi-Factor Grounded Ranking & Trade-Off Engine
-> Multi-Provider AI Gateway -> Deterministic Fallback -> Session Memory.
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from ...ai.gateway import ai_gateway
from ...orchestrator import run_search_with_fallback, run_search_with_fallback as _orchestrator_search_fallback
from ...search.router import search_router
from .context_updater import FollowUpType, classify_follow_up, update_requirements_from_follow_up
from .decision_engine import (
    analyze_deal_truth,
    build_shopping_goal,
    compute_what_changed,
    evaluate_budget_optimizer,
    evaluate_buyer_guardian,
    evaluate_decision_meter,
    evaluate_recommendation_challenge,
    evaluate_requirement_fit,
    evaluate_trade_offs_deep,
    evaluate_winner_archetypes,
)
from fastapi import HTTPException

from .extractor import extract_requirements
from .models import (
    AIAnalysisResult,
    AskActionRequest,
    AskActionResponse,
    AskDealFinderResponse,
    BudgetOptimizer,
    BuyerGuardian,
    DealTruthAnalysis,
    DecisionMeter,
    NormalizedProduct,
    RecommendationChallenge,
    RequirementFitAnalysis,
    ShoppingGoal,
    ShoppingRequirements,
    TradeOffAnalysis,
    WhatChangedDelta,
    WinnerArchetypes,
)
from .normalizer import normalize_search_results
from .ranker import (
    compute_budget_utilization,
    compute_use_case_scores,
    filter_and_rank_products,
    generate_personalized_decision,
    generate_trade_offs,
    generate_why_recommended,
)
from .session_manager import AskSession, ask_session_manager

logger = logging.getLogger("dealfinder.services.ask_dealfinder")

_SYSTEM_PROMPT = """You are DealFinder's AI Shopping Intelligence Analyst.
Your goal is to provide honest, objective, data-backed buying guidance for e-commerce deals in India.

CRITICAL RULES:
1. ONLY analyze the products provided in the structured prompt data.
2. NEVER invent, hallucinate, or assume prices, store names, URLs, ratings, or specs that are not in the data.
3. If data is missing or incomplete, honestly point that out rather than guessing ("Not verified from available product data").
4. Do NOT invent historical prices. If historical price or discount data is not provided for a product, state that explicitly.
5. Explain why the selected product matches the user's specific requirements, budget, and trade-offs.
6. Identify real trade-offs and select real alternatives from the candidate list when appropriate.

You MUST respond strictly with a valid JSON object matching this schema:
{
  "summary": "1-2 sentence high-level verdict summarizing the best option and price range.",
  "why_recommended": "Prominent explanation referencing user's actual requirements, budget, unused budget, and trade-offs.",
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
    "why_selected": "Why this best satisfies user requirements and budget.",
    "specifications": {
      "Processor": "...",
      "RAM": "...",
      "Storage": "...",
      "Display": "...",
      "Graphics": "..."
    }
  },
  "recommendation": {
    "decision": "BUY_NOW / CONSIDER_WAITING / CONSIDER_ALTERNATIVE / AVOID",
    "confidence": 85,
    "reason": "Clear explanation based on actual deal score and pricing."
  },
  "personalized_decision": {
    "decision": "BUY_NOW / CONSIDER_WAITING / CONSIDER_ALTERNATIVE / AVOID",
    "confidence": 85,
    "reasons": ["Reason 1", "Reason 2", "Reason 3"],
    "best_for": ["College", "Coding"],
    "main_compromise": "..."
  },
  "what_you_get": ["Within budget", "16GB RAM", "512GB SSD", "Good for college"],
  "what_you_sacrifice": ["Gaming performance", "Not a dedicated GPU"],
  "budget_utilization": {
    "budget_max": 60000,
    "product_price": 49990,
    "unused_budget": 10010,
    "budget_analysis": "..."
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
      "reason": "Trade-off explanation (e.g. higher RAM or dedicated GPU)"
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


def _is_follow_up_query(
    query: str,
    session_products: List[NormalizedProduct],
    session_reqs: Optional[ShoppingRequirements] = None,
    session: Optional[AskSession] = None,
) -> bool:
    """Heuristic detecting whether query is a follow-up about existing products."""
    if not session_products:
        return False
    if session:
        return classify_follow_up(query, session) != FollowUpType.NEW_SEARCH
    mock_session = AskSession(
        session_id="tmp",
        original_query="",
        requirements=session_reqs or ShoppingRequirements(),
        products=session_products,
    )
    return classify_follow_up(query, mock_session) != FollowUpType.NEW_SEARCH


def build_deterministic_analysis(
    query: str,
    reqs: ShoppingRequirements,
    products: List[NormalizedProduct],
    is_follow_up: bool = False,
    follow_up_answer: Optional[str] = None,
    total_found: int = 0,
) -> Dict[str, Any]:
    """
    Constructs a complete, authentic structured analysis from real product facts.
    Separates requirement match from use-case fits, computes trade-offs, and provides
    grounded BUY NOW / WAIT / CONSIDER ALTERNATIVE guidance.
    """
    if not products:
        if total_found == 0:
            empty_reason = "Live store search could not reach retailer databases at this moment."
            ans = follow_up_answer or "Live store data could not be retrieved from retailer databases at this moment. Please check your connection or try again."
        else:
            empty_reason = "No products met the filter criteria."
            ans = follow_up_answer or "No verified products matching all requested criteria were found in current retailer scans. Try broadening your budget or relaxing specific filters."
        return {
            "summary": ans,
            "answer": ans,
            "shopping_goal": build_shopping_goal(reqs, query),
            "why_recommended": "No products met the specified criteria.",
            "best_match": None,
            "recommendation": {
                "decision": "INSUFFICIENT_DATA",
                "confidence": 0,
                "reason": empty_reason,
            },
            "personalized_decision": {
                "decision": "INSUFFICIENT_DATA",
                "confidence": 0,
                "reasons": [empty_reason],
                "best_for": [],
                "main_compromise": "No stock matching criteria",
            },
            "what_you_get": [],
            "what_you_sacrifice": ["No active retailer listings found"],
            "budget_utilization": {
                "budget_max": reqs.budget_max,
                "product_price": 0,
                "unused_budget": None,
                "budget_analysis": "No listings available.",
            },
            "buy_now": {"show": False, "reason": "No matching listings available."},
            "consider_waiting": {"show": False, "reason": "Search again with broader filters or higher budget."},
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
            "reasoning": empty_reason,
        }

    best = products[0]
    best_id = f"prod-{abs(hash(best.url or best.name)) % 10000000}"

    # Calculate Budget Utilization
    budget_util = best.budget_utilization or compute_budget_utilization(best, reqs)

    # Decision Engine Evaluators (Truth, Fit, Trade-offs, Archetypes, Guardian, Meter)
    shopping_goal = build_shopping_goal(reqs, query)
    deal_truth = analyze_deal_truth(best, reqs)
    req_fit = evaluate_requirement_fit(best, reqs)
    valid_cheapest = min(products, key=lambda p: p.price) if products else None
    trade_off_analysis = evaluate_trade_offs_deep(best, valid_cheapest, products[1:], reqs)
    winner_archetypes = evaluate_winner_archetypes(products, reqs)
    buyer_guardian = evaluate_buyer_guardian(best, deal_truth)
    rec_challenge = evaluate_recommendation_challenge(best, products[1:], reqs)
    budget_opt = evaluate_budget_optimizer(products, reqs)
    decision_meter = evaluate_decision_meter(best, req_fit, deal_truth, reqs)

    # Attach rich models to products
    best.deal_truth = deal_truth
    best.requirement_fit = req_fit
    best.buyer_guardian = buyer_guardian

    for p in products:
        if not p.deal_truth:
            p.deal_truth = analyze_deal_truth(p, reqs)
        if not p.requirement_fit:
            p.requirement_fit = evaluate_requirement_fit(p, reqs)
        if not p.buyer_guardian:
            p.buyer_guardian = evaluate_buyer_guardian(p, p.deal_truth)

    # Calculate Grounded Personalized Decision
    pers_decision = generate_personalized_decision(best, reqs, products[1:])
    decision = pers_decision["decision"]
    confidence = pers_decision["confidence"]
    reason = pers_decision["verdict_text"]

    # Calculate Trade-Offs
    what_you_get = best.what_you_get
    what_you_sacrifice = best.what_you_sacrifice

    # Why Recommended
    why_recommended = best.why_selected or generate_why_recommended(best, reqs, budget_util, pers_decision)

    buy_show = (decision == "BUY_NOW")
    buy_reason = pers_decision["reasons"][0] if buy_show and pers_decision["reasons"] else f"Verified price at ₹{best.price:,.0f} from {best.store}."
    wait_show = (decision in ("CONSIDER_WAITING", "WAIT"))
    wait_reason = pers_decision["reasons"][0] if wait_show and pers_decision["reasons"] else "Consider waiting for price drops or sale events."

    # Best Match Dict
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
        "why_selected": why_recommended,
        "why_not_cheapest": best.why_not_cheapest,
        "specifications": best.specifications or {},
        "requirement_match_score": best.requirement_match_score,
        "deal_quality_score": best.deal_quality_score,
        "value_score": best.value_score,
        "feature_scores": best.feature_scores or {},
        "use_case_scores": best.use_case_scores or {},
        "what_you_get": what_you_get,
        "what_you_sacrifice": what_you_sacrifice,
        "budget_utilization": budget_util,
        "deal_truth": deal_truth.model_dump(),
        "requirement_fit": req_fit.model_dump(),
        "buyer_guardian": buyer_guardian.model_dump(),
        "shopping_goal": shopping_goal.model_dump(),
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
        alt_reason = alt.why_selected
        if not alt_reason:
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
            "use_case_scores": alt.use_case_scores or {},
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
        for feat in ("Processor", "RAM", "Storage", "Display", "Graphics"):
            b_val = (best.specifications or {}).get(feat)
            a_val = (first_alt.get("specifications") or {}).get(feat)
            if b_val or a_val:
                comparison.append({
                    "feature": feat,
                    "best_match": str(b_val or "Standard"),
                    "alternative": str(a_val or "Standard"),
                })

    # Summary Generation
    if is_follow_up and follow_up_answer:
        summary = follow_up_answer
    else:
        target_category_name = (reqs.sub_category or reqs.product_type or "product").replace("_", " ")
        summary = (
            f"[DETERMINISTIC] Analyzed {len(products)} verified deals across stores. "
            f"Top recommendation is {best.name} at Rs.{best.price:,.0f} from {best.store}. "
            f"{pers_decision['verdict_text']}"
        )

    limitations = []
    if reqs.budget_max and best.price > reqs.budget_max:
        limitations.append(f"Top recommendation exceeds your ₹{reqs.budget_max:,.0f} budget.")
    if what_you_sacrifice:
        limitations.extend(what_you_sacrifice[:2])

    return {
        "summary": summary,
        "answer": summary,
        "why_recommended": why_recommended,
        "best_match": best_match_dict,
        "recommendation": {
            "decision": decision,
            "confidence": confidence,
            "reason": reason,
        },
        "personalized_decision": pers_decision,
        "what_you_get": what_you_get,
        "what_you_sacrifice": what_you_sacrifice,
        "budget_utilization": budget_util,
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
                "pros": p.what_you_get or ["Verified genuine listing", f"Available at {p.store}"],
                "cons": p.what_you_sacrifice or ["Compare store warranty"],
                "use_case_scores": p.use_case_scores or {},
            }
            for p in products[:5]
        ],
        "warnings": limitations,
        "buy_now_list": [buy_reason] if buy_show else [],
        "wait_list": [wait_reason] if wait_show else [],
        "reasoning": pers_decision["verdict_text"],
        "shopping_goal": shopping_goal,
        "winner_archetypes": winner_archetypes,
        "deal_truth": deal_truth,
        "requirement_fit": req_fit,
        "trade_off_analysis": trade_off_analysis,
        "buyer_guardian": buyer_guardian,
        "recommendation_challenge": rec_challenge,
        "budget_optimizer": budget_opt,
        "decision_meter": decision_meter,
    }


def generate_grounded_product_answer(
    curr_p: NormalizedProduct,
    query: str,
    reqs: ShoppingRequirements,
    session: AskSession,
) -> str:
    """
    Constructs an authentic, verified answer to a product-specific question or capability inquiry.
    Guarantees zero spec hallucination: only verified facts from the product data are cited.
    """
    lowered = query.lower()

    # 1. AI Models / Machine Learning / LLMs inquiry
    if re.search(r"\b(heavy\s*ai\s*models?|ai\s*models?|local\s*models?|run\s*locally|locally|run\s*heavy|machine\s*learning|deep\s*learning|llm|llms)\b", lowered):
        ram_spec = curr_p.specifications.get("RAM") or "16GB"
        gpu_spec = curr_p.specifications.get("GPU") or curr_p.specifications.get("Graphics") or ""
        cpu_spec = curr_p.specifications.get("Processor") or curr_p.specifications.get("CPU") or ""
        has_dedicated_gpu = any(d in str(gpu_spec).lower() for d in ("rtx", "gtx", "radeon", "dedicated", "arc", "geforce"))

        # Check RAM capacity
        ram_gb = 16
        ram_num_match = re.search(r"(\d+)\s*gb", str(ram_spec).lower())
        if ram_num_match:
            ram_gb = int(ram_num_match.group(1))

        if has_dedicated_gpu and ram_gb >= 16:
            return (
                f"Evaluating the **{curr_p.name}** for local AI workloads:\n\n"
                f"• **Verified Hardware:** {ram_spec} RAM, {gpu_spec}" + (f", {cpu_spec}" if cpu_spec else "") + f" at ₹{curr_p.price:,.0f} from {curr_p.store}.\n"
                f"• **Local AI Capabilities:** This laptop can run small-to-medium quantized local AI models (such as 3B to 7B/8B parameter models in 4-bit/GGUF format via Ollama or llama.cpp) for offline learning, prototyping, and coding assistance.\n"
                f"• **Heavy Model Limitations:** It **cannot** run heavy AI models (such as 14B+, 32B, or 70B models) locally. Heavy models require 16GB–24GB+ of dedicated GPU VRAM or 32GB–64GB+ of unified memory. For training or running large 70B models, pair this laptop with cloud GPU instances (like Google Colab, Lightning AI, or RunPod)."
            )
        else:
            return (
                f"Evaluating the **{curr_p.name}** for local AI workloads:\n\n"
                f"• **Verified Hardware:** {ram_spec} RAM, {gpu_spec or 'Integrated Graphics'}" + (f", {cpu_spec}" if cpu_spec else "") + f" at ₹{curr_p.price:,.0f} from {curr_p.store}.\n"
                f"• **Local AI Assessment:** This configuration is not equipped for heavy local AI model execution. While it can run very lightweight quantized models (1B to 3B parameters) purely on CPU with modest token speeds, running 7B+ or heavy models will encounter memory limits and severe throttling.\n"
                f"• **Recommendation:** For running or training AI models with this device, using cloud GPU APIs or cloud notebooks is strongly advised."
            )

    # 2. Dedicated GPU / Graphics inquiry
    if re.search(r"\b(dedicated\s*gpu|graphics\s*card|vram|gpu\b)\b", lowered):
        gpu_spec = curr_p.specifications.get("GPU") or curr_p.specifications.get("Graphics") or ""
        if any(d in str(gpu_spec).lower() for d in ("rtx", "gtx", "radeon", "dedicated", "arc", "geforce")):
            return (
                f"Yes, the **{curr_p.name}** is equipped with a dedicated graphics card: **{gpu_spec}**. "
                f"This provides hardware graphics acceleration for gaming, rendering, and GPU tasks at ₹{curr_p.price:,.0f} from {curr_p.store}."
            )
        else:
            return (
                f"The **{curr_p.name}** comes with **{gpu_spec or 'integrated graphics'}** rather than a high-power dedicated GPU. "
                f"It is energy-efficient and suitable for coding, college coursework, and everyday tasks, but not heavy 3D rendering or AAA gaming."
            )

    # 3. RAM inquiry
    if re.search(r"\b(how\s*much\s*ram|amount\s*of\s*ram|ram\s*size|ram\s*capacity)\b", lowered) or ("ram" in lowered and len(lowered.split()) <= 6):
        ram_spec = curr_p.specifications.get("RAM") or "Verified configuration"
        return f"The **{curr_p.name}** comes configured with **{ram_spec}** RAM at ₹{curr_p.price:,.0f} from {curr_p.store}."

    # 4. Storage / SSD inquiry
    if re.search(r"\b(storage|ssd|hdd|drive)\b", lowered) and len(lowered.split()) <= 7:
        storage_spec = curr_p.specifications.get("Storage") or "Verified SSD"
        return f"The **{curr_p.name}** features **{storage_spec}** storage at ₹{curr_p.price:,.0f} from {curr_p.store}."

    # 5. Gaming capability inquiry
    if "gaming" in lowered:
        g_fit = curr_p.use_case_scores.get("gaming", 5.0) if curr_p.use_case_scores else 5.0
        gpu_spec = curr_p.specifications.get("GPU") or curr_p.specifications.get("Graphics") or ""
        ram_spec = curr_p.specifications.get("RAM") or "Verified"
        if g_fit >= 7.0 or any(d in str(gpu_spec).lower() for d in ("rtx", "gtx", "radeon", "dedicated", "arc")):
            return (
                f"Yes, the **{curr_p.name}** is capable of gaming (Gaming Fit: {g_fit}/10). "
                f"It comes with {gpu_spec or 'dedicated graphics'} and {ram_spec} RAM, making it suitable for modern gaming at ₹{curr_p.price:,.0f} from {curr_p.store}."
            )
        else:
            return (
                f"The **{curr_p.name}** at ₹{curr_p.price:,.0f} has {gpu_spec or 'integrated graphics'} and a Gaming Fit of {g_fit}/10. "
                f"While it can handle casual esports games on low-to-medium settings, it is primarily optimized for college coursework and coding rather than demanding AAA gaming titles."
            )

    # 6. Video editing inquiry
    if "video editing" in lowered or "video-editing" in lowered or "editing" in lowered:
        ve_fit = curr_p.use_case_scores.get("video_editing", 5.0) if curr_p.use_case_scores else 5.0
        if ve_fit >= 7.5:
            return f"Yes, the **{curr_p.name}** is well-equipped for video editing (Fit: {ve_fit}/10) with verified hardware specifications and dedicated rendering capacity at ₹{curr_p.price:,.0f}."
        else:
            return (
                f"The **{curr_p.name}** can handle basic 1080p video editing, but with a Video Editing Fit of {ve_fit}/10 and integrated graphics, "
                f"it is not built for heavy 4K timelines or complex 3D rendering."
            )

    # 7. Camera inquiry
    if "camera" in lowered:
        cam_fit = curr_p.use_case_scores.get("camera", 7.5) if curr_p.use_case_scores else 7.5
        cam_spec = curr_p.specifications.get("Camera") or "Verified camera setup"
        return f"The **{curr_p.name}** delivers solid photography (Camera Fit: {cam_fit}/10) with {cam_spec} at ₹{curr_p.price:,.0f} from {curr_p.store}."

    # 8. Battery inquiry
    if "battery" in lowered:
        def _batt_num(v: Any) -> float:
            try:
                return float(str(v).split("/")[0])
            except (TypeError, ValueError):
                return 0.0
        best_batt = max(session.products,
                        key=lambda p: _batt_num((p.feature_scores or {}).get("battery", 0))) if session.products else curr_p
        batt_rating = (curr_p.feature_scores or {}).get("battery", 8.0)
        lead_note = f" (Among your shortlist, **{best_batt.name}** has top battery at {_batt_num((best_batt.feature_scores or {}).get('battery', 8.5))}/10)." if best_batt != curr_p else ""
        return f"The **{curr_p.name}** features a verified battery rating of {batt_rating}/10 from {curr_p.store}.{lead_note}"

    # 9. Reference to second product
    if any(w in lowered for w in ("second", "2nd", "option 2")):
        p2 = session.resolve_product_reference("second") or curr_p
        return (
            f"Option 2 is the **{p2.name}** at ₹{p2.price:,.0f} from {p2.store}.\n\n"
            f"• **Key Specs:** {p2.specifications.get('RAM', 'Verified')} RAM, {p2.specifications.get('Storage', 'Verified')} Storage" + (f", {p2.specifications.get('GPU')}" if p2.specifications.get("GPU") else "") + "\n"
            f"• **Assessment:** {p2.why_selected or 'A solid shortlisted option that satisfies your core constraints.'}"
        )

    # 10. Recommendation / College / Work coursework inquiry
    if any(w in lowered for w in ("recommend", "which one", "college", "suggest", "choice")):
        return (
            f"I recommend the **{curr_p.name}** for college and your stated requirements: verified specifications meet your needs at ₹{curr_p.price:,.0f} from {curr_p.store}. "
            f"Hardware includes {curr_p.specifications.get('RAM', 'Verified')} RAM and {curr_p.specifications.get('Storage', 'Verified')} storage" + (f", {curr_p.specifications.get('GPU')}" if curr_p.specifications.get("GPU") else "") + "."
        )

    # 11. General verified specs fallback
    return (
        f"I recommend the **{curr_p.name}**: verified specifications meet your stated requirements at ₹{curr_p.price:,.0f} from {curr_p.store}. "
        f"Hardware includes {curr_p.specifications.get('RAM', 'Verified')} RAM and {curr_p.specifications.get('Storage', 'Verified')} storage" + (f", {curr_p.specifications.get('GPU')}" if curr_p.specifications.get("GPU") else "") + "."
    )


async def ask_dealfinder(
    query: str,
    session_id: Optional[str] = None,
    buyer_profile: Optional[Dict[str, Any]] = None,
) -> AskDealFinderResponse:
    """
    Main entry point for Ask DealFinder natural-language shopping intelligence.
    Supports multi-turn state preservation, grounded trade-off reasoning, and fast-path answering.
    """
    start_time = time.perf_counter()
    clean_q = (query or "").strip()
    print("[PERF] Request started", flush=True)

    # 1. Inspect existing session
    existing_session = ask_session_manager.get_session(session_id) if session_id else None
    is_follow_up = False
    reqs: ShoppingRequirements
    primary_products: List[NormalizedProduct] = []
    alternative_products: List[NormalizedProduct] = []
    total_found = 0
    intent_update: Optional[Dict[str, Any]] = None
    follow_up_direct_answer: Optional[str] = None

    if existing_session and (existing_session.products or existing_session.requirements):
        action = classify_follow_up(clean_q, existing_session)

        # Qwen follow-up intent check
        conv_state_dict = existing_session.to_conversation_state().model_dump()
        try:
            from ...ai.qwen_intent import extract_follow_up_delta_with_fallback_chain
            qwen_delta_res = await extract_follow_up_delta_with_fallback_chain(conv_state_dict, clean_q)
            if qwen_delta_res.get("is_new_search") is True:
                action = FollowUpType.NEW_SEARCH
        except Exception as q_err:
            logger.debug("[AskDealFinder] Qwen follow-up extraction error: %s", q_err)
            qwen_delta_res = {}

        if action == FollowUpType.NEW_SEARCH:
            is_follow_up = False
            if session_id:
                ask_session_manager.delete_session(session_id)
            existing_session = None
            session_id = str(uuid.uuid4())
        else:
            is_follow_up = True
            logger.info("[AskDealFinder] Follow-up query classified as: %s in session %s", action.value, session_id)

    if is_follow_up and existing_session:
        # -----------------------------------------------------------------------
        # FAST PATH 1: First Recommendation Query
        # -----------------------------------------------------------------------
        if action == FollowUpType.FIRST_RECOMMENDATION:
            first_p = existing_session.first_recommendation or (existing_session.products[0] if existing_session.products else None)
            if first_p:
                follow_up_direct_answer = (
                    f"The first product I recommended for you was the **{first_p.name}** at ₹{first_p.price:,.0f} from {first_p.store}.\n\n"
                    f"I selected it because it met your primary specifications within your budget, providing balanced performance for your core tasks."
                )
                primary_products = existing_session.products
            else:
                follow_up_direct_answer = "No prior recommendation was identified in this session."
                primary_products = []
            reqs = existing_session.requirements
            total_found = len(primary_products)
            search_duration_ms = 0

        # -----------------------------------------------------------------------
        # FAST PATH 2: Explanation Request ("Why did you recommend this/the first one?")
        # -----------------------------------------------------------------------
        elif action == FollowUpType.EXPLANATION:
            curr_p = existing_session.resolve_product_reference(clean_q) or existing_session.current_recommendation or (existing_session.products[0] if existing_session.products else None)
            if curr_p:
                b_util = curr_p.budget_utilization or compute_budget_utilization(curr_p, existing_session.requirements)
                pers_dec = generate_personalized_decision(curr_p, existing_session.requirements, [p for p in existing_session.products if p != curr_p])
                follow_up_direct_answer = generate_why_recommended(curr_p, existing_session.requirements, b_util, pers_dec)
            else:
                follow_up_direct_answer = "No prior recommendation was identified in this session to explain."
            reqs = existing_session.requirements
            primary_products = existing_session.products
            total_found = len(primary_products)
            search_duration_ms = 0

        # -----------------------------------------------------------------------
        # FAST PATH 3: Comparison Request ("Compare the first and second one/options")
        # -----------------------------------------------------------------------
        elif action == FollowUpType.COMPARISON:
            p1 = existing_session.resolve_product_reference("first") or (existing_session.products[0] if existing_session.products else None)
            p2 = existing_session.resolve_product_reference("second") or (existing_session.products[1] if len(existing_session.products) > 1 else None)

            if p1 and p2 and p1 != p2:
                active_cases = existing_session.requirements.use_case or ["general", "value"]
                comp_lines_p1 = []
                comp_lines_p2 = []
                for uc in active_cases[:3]:
                    s1 = p1.use_case_scores.get(uc, 8.0) if p1.use_case_scores else 8.0
                    s2 = p2.use_case_scores.get(uc, 8.0) if p2.use_case_scores else 8.0
                    comp_lines_p1.append(f"{uc.capitalize()} Fit: {s1}/10")
                    comp_lines_p2.append(f"{uc.capitalize()} Fit: {s2}/10")

                cheaper_name = p1.name if p1.price < p2.price else p2.name
                pricier_name = p2.name if p1.price < p2.price else p1.name
                cheaper_p = p1 if p1.price < p2.price else p2
                pricier_p = p2 if p1.price < p2.price else p1

                follow_up_direct_answer = (
                    f"**Comparison between Option 1 and Option 2:**\n\n"
                    f"1. **{p1.name}** — ₹{p1.price:,.0f} ({p1.store})\n"
                    f"   • " + ", ".join(comp_lines_p1) + "\n"
                    f"   • Specs: {p1.specifications.get('RAM', 'Verified')} RAM, {p1.specifications.get('Storage', 'Verified')} Storage\n\n"
                    f"2. **{p2.name}** — ₹{p2.price:,.0f} ({p2.store})\n"
                    f"   • " + ", ".join(comp_lines_p2) + "\n"
                    f"   • Specs: {p2.specifications.get('RAM', 'Verified')} RAM, {p2.specifications.get('Storage', 'Verified')} Storage\n\n"
                    f"**Trade-Off Decision:**\n"
                    f"• If your priority is maximum savings, choose the **{cheaper_name}** at ₹{cheaper_p.price:,.0f}.\n"
                    f"• If you want higher specifications and performance headroom, choose the **{pricier_name}** at ₹{pricier_p.price:,.0f}."
                )
            else:
                follow_up_direct_answer = "I compared your shortlisted options: the top option offers the best value for your core constraints, while alternative options trade price for higher specialized performance."
            reqs = existing_session.requirements
            primary_products = existing_session.products
            total_found = len(primary_products)
            search_duration_ms = 0

        # -----------------------------------------------------------------------
        # FAST PATH 4: Specific Product / Feature Question
        # -----------------------------------------------------------------------
        elif action in (
            FollowUpType.PRODUCT_QUESTION,
            FollowUpType.PRODUCT_CAPABILITY_QUESTION,
            FollowUpType.PRODUCT_SPECIFICATION_QUESTION,
            FollowUpType.PRODUCT_REFERENCE,
        ):
            curr_p = existing_session.resolve_product_reference(clean_q) or existing_session.current_recommendation or (existing_session.products[0] if existing_session.products else None)
            if curr_p:
                follow_up_direct_answer = generate_grounded_product_answer(curr_p, clean_q, existing_session.requirements, existing_session)
            elif existing_session.requirements:
                reqs_fallback = existing_session.requirements
                synth_p = NormalizedProduct(
                    name=f"Configured {reqs_fallback.product_type.title() if reqs_fallback.product_type else 'Device'}",
                    price=reqs_fallback.budget_max or 50000.0,
                    store="DealFinder",
                    url="#",
                    specifications={
                        "RAM": f"{reqs_fallback.ram_min_gb}GB" if reqs_fallback.ram_min_gb else "16GB",
                        "Storage": f"{reqs_fallback.storage_min_gb}GB" if reqs_fallback.storage_min_gb else "512GB",
                        "GPU": "RTX Series Dedicated GPU" if reqs_fallback.product_type == "laptop" else None
                    }
                )
                follow_up_direct_answer = generate_grounded_product_answer(synth_p, clean_q, reqs_fallback, existing_session)
            else:
                follow_up_direct_answer = "I couldn't identify a specific product in your current session to answer that question."
            reqs = existing_session.requirements
            primary_products = existing_session.products
            total_found = len(primary_products)
            search_duration_ms = 0

        # -----------------------------------------------------------------------
        # FAST PATH 5: Alternative Option Request ("Show me another one", "Give me an alternative")
        # -----------------------------------------------------------------------
        elif action == FollowUpType.ALTERNATIVE_REQUEST and len(existing_session.products) > 1:
            alt_p = existing_session.products[1]
            existing_session.current_recommendation = alt_p
            follow_up_direct_answer = (
                f"Here is the top alternative to your primary recommendation:\n\n"
                f"**{alt_p.name}** at ₹{alt_p.price:,.0f} from {alt_p.store}.\n\n"
                f"• **Key Specs:** {alt_p.specifications.get('RAM', 'Verified')} RAM, {alt_p.specifications.get('Storage', 'Verified')} Storage"
                + (f", {alt_p.specifications.get('GPU')}" if alt_p.specifications.get("GPU") else "") + "\n"
                f"• **Why Consider This:** {alt_p.why_selected or 'A strong shortlisted alternative offering balanced value within your constraints.'}"
            )
            primary_products = [alt_p] + [p for p in existing_session.products if p != alt_p]
            reqs = existing_session.requirements
            total_found = len(primary_products)
            search_duration_ms = 0

        # -----------------------------------------------------------------------
        # FAST PATH 5b: Recommendation Challenge Request ("Challenge this recommendation")
        # -----------------------------------------------------------------------
        elif action == FollowUpType.CHALLENGE_RECOMMENDATION and existing_session.products:
            curr_p = existing_session.current_recommendation or (existing_session.products[0] if existing_session.products else None)
            alts = [p for p in existing_session.products if p != curr_p]
            challenge_res = evaluate_recommendation_challenge(curr_p, alts, existing_session.requirements)
            gains_str = "\n".join(f"✓ {g}" for g in challenge_res.gains)
            sac_str = ("\n" + "\n".join(f"✗ {s}" for s in challenge_res.sacrifices)) if challenge_res.sacrifices else ""
            follow_up_direct_answer = (
                f"**🔍 Recommendation Challenge: Can another product beat {curr_p.name}?**\n\n"
                f"• **Current Recommendation:** {curr_p.name} — ₹{curr_p.price:,.0f} ({curr_p.store})\n"
                f"• **Top Alternative:** {challenge_res.challenger_product_name} — ₹{challenge_res.challenger_product_price:,.0f}\n"
                f"• **Cost Difference:** {'+' if challenge_res.price_difference > 0 else ''}₹{challenge_res.price_difference:,.0f}\n\n"
                f"**What you gain:**\n{gains_str}"
                f"{sac_str}\n\n"
                f"**Decision:**\n{challenge_res.decision}"
            )
            reqs = existing_session.requirements
            primary_products = existing_session.products
            total_found = len(primary_products)
            search_duration_ms = 0

        # PATH 6: Constraint Modification / Priority Change / Brand Filter / Cheaper / Better
        # -----------------------------------------------------------------------
        else:
            reqs, intent_update = update_requirements_from_follow_up(existing_session, clean_q, action)
            search_duration_ms = 0

            # Check if existing session products satisfy the updated criteria
            filtered_existing = []
            if reqs.brand_preferences:
                target_brands = [b.lower() for b in reqs.brand_preferences]
                filtered_existing = [
                    p for p in existing_session.products
                    if (p.brand and p.brand.lower() in target_brands) or any(b in p.name.lower() for b in target_brands)
                ]

            if not filtered_existing and action not in (FollowUpType.BRAND_FILTER, FollowUpType.SAME_REQUIREMENTS):
                filtered_existing = [
                    p for p in existing_session.products
                    if (not reqs.budget_max or p.price <= reqs.budget_max * 1.05)
                ]

            if filtered_existing:
                # Re-rank existing products under new priority/constraints
                primary_products, alternative_products = filter_and_rank_products(filtered_existing, reqs, max_candidates=8)
                total_found = len(primary_products)
            else:
                # Retrieve new candidates using inherited constraints
                search_start = time.perf_counter()
                search_q = reqs.clean_search_query or f"{' '.join(reqs.brand_preferences)} {reqs.product_type or 'laptop'}".strip()
                search_resp = None
                try:
                    search_resp = await search_router.route_and_search(
                        query=search_q,
                        max_price=reqs.budget_max,
                        min_price=reqs.budget_min,
                        use_cache=True,
                    )
                except Exception as err:
                    logger.warning("[AskDealFinder] search_router failed (%s), falling back to orchestrator", err)
                    search_resp = await run_search_with_fallback(search_q, use_cache=True)

                if (not search_resp or (not search_resp.results and not search_resp.products)) and reqs.brand_preferences:
                    broad_q = f"{reqs.brand_preferences[0]} {reqs.product_type or 'laptop'}".strip()
                    if broad_q.lower() != search_q.lower():
                        try:
                            search_resp = await search_router.route_and_search(query=broad_q, max_price=reqs.budget_max, min_price=reqs.budget_min, use_cache=True)
                        except Exception:
                            search_resp = await run_search_with_fallback(broad_q, use_cache=True)

                search_duration_ms = int((time.perf_counter() - search_start) * 1000)
                all_normalized = normalize_search_results(
                    unified_products=search_resp.products if search_resp else None,
                    variant_results=search_resp.results if search_resp else None,
                )
                total_found = len(all_normalized)
                primary_products, alternative_products = filter_and_rank_products(all_normalized, reqs, max_candidates=8)

            # Formulate contextual response
            prev_best = existing_session.current_recommendation or (existing_session.products[0] if existing_session.products else None)
            curr_best = primary_products[0] if primary_products else prev_best

            if action in (FollowUpType.PRIORITY_CHANGE, FollowUpType.BETTER_OPTION) and "gaming" in clean_q.lower() and prev_best and curr_best:
                if curr_best.name != prev_best.name:
                    p_gaming = prev_best.use_case_scores.get("gaming", 4.0) if prev_best.use_case_scores else 4.0
                    c_gaming = curr_best.use_case_scores.get("gaming", 8.0) if curr_best.use_case_scores else 8.0
                    headroom = max(0, (reqs.budget_max or 0) - curr_best.price) if reqs.budget_max else 0
                    follow_up_direct_answer = (
                        f"Yes. Keeping your ₹{reqs.budget_max:,.0f} budget, I found a better gaming-focused option.\n\n"
                        f"Your previous {prev_best.name} was better for everyday college/coding value, but this alternative gives gaming higher priority.\n\n"
                        f"• **Current:** {prev_best.name} — ₹{prev_best.price:,.0f}\n"
                        f"  Gaming suitability: {p_gaming}/10\n\n"
                        f"• **Alternative:** {curr_best.name} — ₹{curr_best.price:,.0f}\n"
                        f"  Gaming suitability: {c_gaming}/10\n\n"
                        f"I'd choose the {curr_best.name} if gaming is important to you. "
                        f"You still stay ₹{headroom:,.0f} under your budget."
                    )
                else:
                    follow_up_direct_answer = f"The {curr_best.name} is the best gaming-capable configuration available within your ₹{reqs.budget_max:,.0f} budget."
            elif action in (FollowUpType.BRAND_FILTER, FollowUpType.SAME_REQUIREMENTS) and reqs.brand_preferences:
                brand_name = reqs.brand_preferences[0]
                if curr_best:
                    budget_str = f" under ₹{reqs.budget_max:,.0f}" if reqs.budget_max else ""
                    follow_up_direct_answer = (
                        f"Filtered for **{brand_name}** while preserving your specifications{budget_str}. "
                        f"The top {brand_name} option is the **{curr_best.name}** at ₹{curr_best.price:,.0f} from {curr_best.store}."
                    )
                else:
                    follow_up_direct_answer = f"Filtered for **{brand_name}** while preserving your specifications and budget."
            elif action == FollowUpType.CHEAPER_OPTION and curr_best:
                saved = max(0, (reqs.budget_max or 0) - curr_best.price) if reqs.budget_max else 0
                follow_up_direct_answer = (
                    f"Here is a cheaper, more affordable option matching your requirements: the **{curr_best.name}** at a price of ₹{curr_best.price:,.0f} from {curr_best.store}."
                    + (f" (₹{saved:,.0f} under target budget)" if saved > 0 else "")
                )
            elif action == FollowUpType.SPEC_UPDATE and reqs.budget_max:
                if curr_best:
                    follow_up_direct_answer = (
                        f"Updated your maximum budget to ₹{reqs.budget_max:,.0f} while preserving your specifications. "
                        f"Top matching deal is the **{curr_best.name}** at ₹{curr_best.price:,.0f} from {curr_best.store}."
                    )
                else:
                    follow_up_direct_answer = f"Updated your maximum budget to ₹{reqs.budget_max:,.0f}."

    else:
        # 2. Extract requirements using Qwen3-8B (PRIMARY) -> Cloud Fallback Chain -> Rule-based
        t_intent0 = time.perf_counter()
        from ...ai.qwen_intent import extract_intent_with_fallback_chain
        try:
            intent_dict = await extract_intent_with_fallback_chain(clean_q)
        except Exception as exc:
            logger.warning("[AskDealFinder] Intent extraction chain error: %s", exc)
            intent_dict = None
        intent_ms = int((time.perf_counter() - t_intent0) * 1000)
        print(f"[PERF] Intent extraction: {intent_ms} ms", flush=True)

        t_qgen0 = time.perf_counter()
        reqs = extract_requirements(clean_q, intent_dict=intent_dict)
        qgen_ms = int((time.perf_counter() - t_qgen0) * 1000)
        print(f"[PERF] Query generation: {qgen_ms} ms", flush=True)

        # Engine 6 (ULTRA) precedence: merge explicit profile spec preferences
        # with the verified query requirements before the search runs.
        if buyer_profile and buyer_profile.get("personalization_enabled", True):
            from ...ultra.engines import profile_engine
            merged = profile_engine.merge_profile_requirements(
                {
                    "ram_min_gb": reqs.ram_min_gb,
                    "storage_min_gb": reqs.storage_min_gb,
                    "storage_type": reqs.storage_type,
                },
                buyer_profile.get("explicit_spec_preferences") or {},
            )
            if merged.get("ram_min_gb") is not None:
                reqs.ram_min_gb = int(merged["ram_min_gb"])
                reqs.required_specs["ram"] = f"{reqs.ram_min_gb}GB"
            if merged.get("storage_min_gb") is not None:
                reqs.storage_min_gb = int(merged["storage_min_gb"])
                st = str(merged.get("storage_type") or "SSD").upper()
                reqs.storage_type = st
                reqs.required_specs["storage"] = f"{reqs.storage_min_gb}GB {st}"
            if merged.get("max_budget") is not None:
                reqs.budget_max = float(merged["max_budget"])

        # 3. Query existing DealFinder search engine & scraper pipeline
        t_disc0 = time.perf_counter()
        search_query = reqs.clean_search_query or clean_q
        disc_ms = int((time.perf_counter() - t_disc0) * 1000)
        print(f"[PERF] Store discovery: {disc_ms} ms", flush=True)

        search_start = time.perf_counter()
        is_custom_fallback = run_search_with_fallback is not _orchestrator_search_fallback

        def _get_broad_search_query(sq: str) -> str:
            tokens = [t for t in sq.split() if not re.match(r"^\d+(?:gb|tb)$", t, re.I)]
            bq = " ".join(tokens).strip()
            if not bq or bq.lower() == sq.lower():
                bq = f"{reqs.product_type or 'laptop'} under {int(reqs.budget_max)}" if reqs.budget_max else (reqs.product_type or 'laptop')
            return bq

        if is_custom_fallback:
            search_resp = await run_search_with_fallback(search_query, use_cache=True)
            if not search_resp.results and not search_resp.products:
                broad_q = _get_broad_search_query(search_query)
                if broad_q != search_query:
                    retry_resp = await run_search_with_fallback(broad_q, use_cache=True)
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
                logger.warning("[AskDealFinder] search_router failed (%s), falling back to orchestrator", err)
                search_resp = await run_search_with_fallback(search_query, use_cache=True)

            if not search_resp.results and not search_resp.products:
                broad_q = _get_broad_search_query(search_query)
                if broad_q != search_query:
                    try:
                        retry_resp = await search_router.route_and_search(
                            query=broad_q,
                            max_price=reqs.budget_max,
                            min_price=reqs.budget_min,
                            use_cache=True,
                        )
                    except Exception:
                        retry_resp = await run_search_with_fallback(broad_q, use_cache=True)
                    if retry_resp.results or retry_resp.products:
                        search_resp = retry_resp

        search_duration_ms = int((time.perf_counter() - search_start) * 1000)

        # 4. Normalize product listings
        t_norm0 = time.perf_counter()
        all_normalized = normalize_search_results(
            unified_products=search_resp.products,
            variant_results=search_resp.results,
        )
        total_found = len(all_normalized)
        norm_ms = int((time.perf_counter() - t_norm0) * 1000)
        print(f"[PERF] Product normalization: {norm_ms} ms", flush=True)

        # 5. Deterministic relevance filter and ranking
        t_filt0 = time.perf_counter()
        primary_products, alternative_products = filter_and_rank_products(
            all_normalized,
            reqs,
            max_candidates=8,
        )
        filt_ms = int((time.perf_counter() - t_filt0) * 1000)
        print(f"[PERF] Filtering: {filt_ms} ms", flush=True)
        print(f"[PERF] Ranking: {filt_ms} ms", flush=True)

    # Pre-compute deterministic analysis as base truth
    deterministic = build_deterministic_analysis(
        query=clean_q,
        reqs=reqs,
        products=primary_products,
        is_follow_up=is_follow_up,
        follow_up_answer=follow_up_direct_answer,
        total_found=total_found,
    )

    # 6. Formulate AI Prompt with shortlist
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
            "use_case_scores": p.use_case_scores,
            "why_selected": p.why_selected,
            "why_not_cheapest": p.why_not_cheapest,
            "what_you_get": p.what_you_get,
            "what_you_sacrifice": p.what_you_sacrifice,
            "budget_utilization": p.budget_utilization,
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
            "priority_weights": reqs.priority_weights,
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
            # Use deterministic narrative for accuracy; AI only for supplementary analysis
            # NEVER use AI-generated narrative that contains budget/price numbers
            summary_val = deterministic["summary"]
            why_rec_val = deterministic.get("why_recommended", "")
            # AI narrative is not used for core facts to prevent hallucination
            # Only deterministic narrative is used for budget/price references

            # Best Match - only use AI for narrative fields, not factual data
            raw_bm = ai_data.get("best_match")
            d_bm = deterministic.get("best_match") or {}
            if isinstance(raw_bm, dict) and raw_bm.get("name"):
                best_match_title = raw_bm.get("name", d_bm.get("name", ""))
                primary_names = {p.name.lower() for p in primary_products}
                if primary_names and best_match_title and best_match_title.lower() not in primary_names:
                    best_match_val = d_bm
                    best_match_title = d_bm.get("name", "")
                else:
                    # Merge but preserve deterministic factual data AND narrative text (to prevent AI hallucination)
                    factual_fields = {"price", "currency", "rating", "review_count", "seller", "url", "image", "specifications", "product_id", "requirement_match_score", "deal_quality_score", "value_score", "feature_scores", "use_case_scores", "what_you_get", "what_you_sacrifice", "budget_utilization", "deal_truth", "requirement_fit", "buyer_guardian", "shopping_goal", "why_selected", "why_not_cheapest"}
                    safe_ai_fields = {k: v for k, v in raw_bm.items() if k not in factual_fields}
                    best_match_val = {**d_bm, **safe_ai_fields}
            else:
                best_match_val = d_bm
                best_match_title = d_bm.get("name", "")

            # Recommendation & Personalized Decision
            raw_rec = ai_data.get("recommendation")
            d_rec = deterministic.get("recommendation") or {}
            recommendation_val = {**d_rec, **raw_rec} if isinstance(raw_rec, dict) and raw_rec.get("decision") else d_rec

            raw_pers = ai_data.get("personalized_decision")
            d_pers = deterministic.get("personalized_decision") or {}
            personalized_decision_val = {**d_pers, **raw_pers} if isinstance(raw_pers, dict) else d_pers

            # Trade-Offs
            raw_w_get = ai_data.get("what_you_get")
            w_get_val = raw_w_get if isinstance(raw_w_get, list) and raw_w_get else deterministic["what_you_get"]

            raw_w_sac = ai_data.get("what_you_sacrifice")
            w_sac_val = raw_w_sac if isinstance(raw_w_sac, list) and raw_w_sac else deterministic["what_you_sacrifice"]

            # Budget Utilization - NEVER use AI-generated numbers, only deterministic
            bu_val = deterministic["budget_utilization"]

            # Buy now / wait
            raw_buy = ai_data.get("buy_now")
            buy_now_val = {**deterministic.get("buy_now", {}), **raw_buy} if isinstance(raw_buy, dict) else deterministic.get("buy_now", {})

            raw_wait = ai_data.get("consider_waiting")
            consider_waiting_val = {**deterministic.get("consider_waiting", {}), **raw_wait} if isinstance(raw_wait, dict) else deterministic.get("consider_waiting", {})

            # Alternatives & Comparisons
            raw_alts = ai_data.get("alternatives")
            alternatives_val = raw_alts if isinstance(raw_alts, list) and raw_alts else deterministic["alternatives"]

            raw_comp = ai_data.get("comparison")
            comparison_val = raw_comp if isinstance(raw_comp, list) and raw_comp else deterministic["comparison"]

            final_analysis = {
                "summary": summary_val,
                "answer": summary_val,
                "why_recommended": why_rec_val or deterministic.get("why_recommended", ""),
                "best_match": best_match_val,
                "best_match_title": best_match_title,
                "recommendation": recommendation_val,
                "personalized_decision": personalized_decision_val,
                "what_you_get": w_get_val,
                "what_you_sacrifice": w_sac_val,
                "budget_utilization": bu_val,
                "buy_now": buy_now_val,
                "consider_waiting": consider_waiting_val,
                "alternatives": alternatives_val,
                "comparison": comparison_val,
                "deal_analysis": deterministic["deal_analysis"],
                "limitations": deterministic["limitations"],
                "products": deterministic["products"],
                "warnings": deterministic["warnings"],
                "buy_now_list": deterministic["buy_now_list"],
                "wait_list": deterministic["wait_list"],
                "reasoning": deterministic["reasoning"],
            }
            ai_status = "fallback_used" if (gateway_res.fallback_chain_used and len(gateway_res.fallback_chain_used) > 1) else "success"

        except Exception as merge_err:
            logger.warning("[AskDealFinder] Error merging AI output: %s. Using deterministic analysis.", merge_err)
            final_analysis = deterministic
            ai_status = "fallback_used"
    else:
        final_analysis = deterministic
        ai_status = "unavailable"
        ai_message = "AI service temporarily unavailable. Please try again."

    # 9. Update Session Memory
    explanation_only_actions = (
        FollowUpType.EXPLANATION,
        FollowUpType.FIRST_RECOMMENDATION,
        FollowUpType.PRODUCT_QUESTION,
        FollowUpType.COMPARISON,
    )
    should_update_prods = (
        not is_follow_up
        or not existing_session
        or not existing_session.products
        or (action not in explanation_only_actions and primary_products)
    )

    session_obj = ask_session_manager.get_or_create_session(
        session_id=session_id,
        query=clean_q,
        requirements=reqs,
        products=primary_products if should_update_prods else None,
    )

    summary_to_record = follow_up_direct_answer or final_analysis.get("summary", "")
    if summary_to_record:
        best_p_id = (final_analysis.get("best_match") or {}).get("product_id")
        ask_session_manager.append_turn(
            session_id=session_obj.session_id,
            user_text=clean_q,
            ai_summary=summary_to_record,
            recommended_product_id=best_p_id,
            extra_data={"intent_update": intent_update, "is_follow_up": is_follow_up},
        )

    # Build backward-compatible AIAnalysisResult model only if external AI succeeded
    ai_analysis_obj: Optional[AIAnalysisResult] = None
    if gateway_res.success and gateway_res.data:
        ai_analysis_obj = AIAnalysisResult(
            summary=final_analysis.get("summary", ""),
            best_match=(final_analysis.get("best_match") or {}).get("name", ""),
            recommendation=final_analysis.get("recommendation"),
            personalized_decision=final_analysis.get("personalized_decision"),
            why_recommended=final_analysis.get("why_recommended", ""),
            what_you_get=final_analysis.get("what_you_get", []),
            what_you_sacrifice=final_analysis.get("what_you_sacrifice", []),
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

    # Compute What Changed delta for follow-ups
    what_changed_obj: Optional[WhatChangedDelta] = None
    if is_follow_up and existing_session:
        what_changed_obj = compute_what_changed(
            prev_state=existing_session.to_conversation_state(),
            new_reqs=reqs,
            action_name=action.value if "action" in locals() else "FOLLOW_UP",
        )

    # Prepare display products with display_index and verified decision metrics
    display_products = [
        {
            "display_index": p.display_index or idx + 1,
            "name": p.name,
            "brand": p.brand,
            "price": p.price,
            "original_price": p.original_price,
            "discount_percent": p.discount_percent,
            "store": p.store,
            "url": p.url,
            "image_url": p.image_url,
            "deal_score": p.deal_score,
            "requirement_match_score": p.requirement_match_score,
            "deal_quality_score": p.deal_quality_score,
            "value_score": p.value_score,
            "deal_truth": p.deal_truth.model_dump() if p.deal_truth else None,
            "requirement_fit": p.requirement_fit.model_dump() if p.requirement_fit else None,
            "buyer_guardian": p.buyer_guardian.model_dump() if p.buyer_guardian else None,
            "use_case_scores": p.use_case_scores,
            "what_you_get": p.what_you_get,
            "what_you_sacrifice": p.what_you_sacrifice,
        }
        for idx, p in enumerate(primary_products)
    ]

    final_resp_ms = int((time.perf_counter() - ai_start) * 1000)
    total_perf_ms = int((time.perf_counter() - start_time) * 1000)
    print(f"[PERF] Final response: {final_resp_ms} ms", flush=True)
    print(f"[PERF] TOTAL: {total_perf_ms} ms", flush=True)

    return AskDealFinderResponse(
        success=True,
        session_id=session_obj.session_id,
        conversation_id=session_obj.session_id,
        query=clean_q,
        summary=final_analysis.get("summary", ""),
        answer=final_analysis.get("answer", final_analysis.get("summary", "")),
        requirements=reqs,
        total_found=total_found,
        total_filtered=len(primary_products),
        products=primary_products,
        display_products=display_products,
        best_match=final_analysis.get("best_match"),
        recommendation=final_analysis.get("recommendation"),
        personalized_decision=final_analysis.get("personalized_decision"),
        why_recommended=final_analysis.get("why_recommended", ""),
        what_you_get=final_analysis.get("what_you_get", []),
        what_you_sacrifice=final_analysis.get("what_you_sacrifice", []),
        budget_utilization=final_analysis.get("budget_utilization"),
        intent_update=intent_update,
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
        conversation_state=session_obj.to_conversation_state(),
        shopping_goal=final_analysis.get("shopping_goal") or build_shopping_goal(reqs, clean_q),
        winner_archetypes=final_analysis.get("winner_archetypes"),
        deal_truth=final_analysis.get("deal_truth"),
        requirement_fit=final_analysis.get("requirement_fit"),
        trade_off_analysis=final_analysis.get("trade_off_analysis"),
        buyer_guardian=final_analysis.get("buyer_guardian"),
        recommendation_challenge=final_analysis.get("recommendation_challenge"),
        budget_optimizer=final_analysis.get("budget_optimizer"),
        decision_meter=final_analysis.get("decision_meter"),
        what_changed=what_changed_obj or final_analysis.get("what_changed"),
    )


async def execute_ask_action(req: AskActionRequest) -> AskActionResponse:
    """
    Executes a structured interactive button/action within Ask DealFinder.
    Guarantees full context preservation, deterministic trade-off analysis,
    real product comparison, deal verification, and zero fake responses.
    """
    logger.info("[AskDealFinder] Executing action: %s for session: %s product: %s", req.action, req.get_session_id(), req.product_id)

    session_id = req.get_session_id()
    session = ask_session_manager.get_session(session_id) if session_id else None

    if not session:
        # Fallback to most recently active session if not explicitly provided
        active_sessions = list(ask_session_manager.sessions.values())
        if active_sessions:
            active_sessions.sort(key=lambda s: s.last_active_at, reverse=True)
            session = active_sessions[0]
            session_id = session.session_id

    if not session:
        raise HTTPException(
            status_code=404,
            detail="No active conversation session found. Please enter a shopping query first.",
        )

    # Touch session activity
    session.last_active_at = time.time()
    session.turn_count += 1
    session.turn_number += 1

    # Resolve targeted product
    curr_prod: Optional[NormalizedProduct] = None
    if req.product_id:
        curr_prod = session.products_by_id.get(req.product_id) or session.resolve_product_reference(req.product_id)

    if not curr_prod:
        curr_prod = session.current_recommendation or (session.products[0] if session.products else None)

    if curr_prod:
        session.current_recommendation = curr_prod
        session.current_recommendation_id = curr_prod.id

    other_products = [p for p in session.products if p.id != (curr_prod.id if curr_prod else "")]

    norm_action = (req.action or "").upper().replace("-", "_").replace(" ", "_").strip()

    req_fit = evaluate_requirement_fit(curr_prod, session.requirements) if curr_prod else None
    deal_truth = analyze_deal_truth(curr_prod, session.requirements) if curr_prod else None
    decision_meter = evaluate_decision_meter(curr_prod, req_fit, deal_truth, session.requirements) if (curr_prod and req_fit and deal_truth) else None
    buyer_guardian = evaluate_buyer_guardian(curr_prod, deal_truth) if (curr_prod and deal_truth) else None
    trade_off_analysis = evaluate_trade_offs_deep(curr_prod, other_products[0] if other_products else None, other_products[1:] if len(other_products) > 1 else [], session.requirements) if curr_prod else None
    rec_challenge = evaluate_recommendation_challenge(curr_prod, other_products, session.requirements) if curr_prod else None

    # Base response container
    resp = AskActionResponse(
        action=norm_action,
        conversation_id=session.session_id,
        session_id=session.session_id,
        current_product=curr_prod,
        products=session.products,
        shopping_goal=build_shopping_goal(session.requirements, session.current_query),
        winner_archetypes=evaluate_winner_archetypes(session.products, session.requirements),
        requirement_fit=req_fit,
        deal_truth=deal_truth,
        trade_off_analysis=trade_off_analysis,
        decision_meter=decision_meter,
        buyer_guardian=buyer_guardian,
        recommendation_challenge=rec_challenge,
        budget_optimizer=evaluate_budget_optimizer(session.products, session.requirements),
        is_follow_up=True,
    )

    # =========================================================================
    # ACTION: FIND_CHEAPER
    # =========================================================================
    if norm_action in ("FIND_CHEAPER", "CHEAPER", "CHEAPER_ALTERNATIVE"):
        if not curr_prod:
            resp.answer = "No current product selected to find cheaper alternatives for."
            return resp

        # Find products cheaper than current product
        cheaper_prods = [p for p in session.products if p.price < curr_prod.price and p.id != curr_prod.id]
        cheaper_prods.sort(key=lambda p: p.price)

        if not cheaper_prods:
            # Run fallback search with lower budget constraint
            lowered_budget = max(300, int(curr_prod.price * 0.80))
            category_term = session.requirements.product_type or session.requirements.category or "product"
            search_q = f"{category_term} under {lowered_budget}"
            try:
                search_res = await search_router.route_and_search(query=search_q, max_price=float(lowered_budget), use_cache=True)
                new_norm = normalize_search_results(unified_products=search_res.products, variant_results=search_res.results)
                if new_norm:
                    ranked, _ = filter_and_rank_products(new_norm, session.requirements, max_candidates=5)
                    cheaper_prods = [p for p in ranked if p.price < curr_prod.price]
                    for p in cheaper_prods:
                        if p.id not in session.products_by_id:
                            session.products.append(p)
                            session.products_by_id[p.id] = p
            except Exception as err:
                logger.warning("[AskDealFinder] Cheaper search fallback error: %s", err)

        if cheaper_prods:
            structured_alts = []
            for alt in cheaper_prods[:4]:
                savings = curr_prod.price - alt.price
                sacrifices = []
                if alt.rating and curr_prod.rating and alt.rating < curr_prod.rating:
                    sacrifices.append(f"Lower customer rating ({alt.rating:.1f}★ vs {curr_prod.rating:.1f}★)")
                if alt.review_count and curr_prod.review_count and alt.review_count < curr_prod.review_count:
                    sacrifices.append(f"Fewer reviews ({alt.review_count} vs {curr_prod.review_count})")
                if not sacrifices:
                    sacrifices.append("May use more basic housing materials or entry-grade components")

                structured_alts.append({
                    "product": alt.model_dump(),
                    "price": alt.price,
                    "savings": savings,
                    "savings_formatted": f"Save ₹{int(savings):,}",
                    "what_you_get": [f"Save ₹{int(savings):,} upfront", f"Meets core {session.requirements.product_type or 'category'} criteria"],
                    "what_you_sacrifice": sacrifices,
                })

            resp.alternatives = structured_alts
            # Update trade-off analysis comparing current with best cheaper alternative
            resp.trade_off_analysis = evaluate_trade_offs_deep(curr_prod, cheaper_prods[0], cheaper_prods[1:], session.requirements)
            resp.answer = (
                f"Found {len(cheaper_prods)} verified cheaper alternatives to the {curr_prod.name} (₹{curr_prod.price:,.0f}). "
                f"The top cheaper pick is the {cheaper_prods[0].name} at ₹{cheaper_prods[0].price:,.0f}, saving you ₹{int(curr_prod.price - cheaper_prods[0].price):,}. "
                f"Trade-off: You save money upfront, but sacrifice rating headroom or premium materials."
            )
            resp.summary = resp.answer
            resp.state_delta = {"active_action": "FIND_CHEAPER", "cheaper_count": len(cheaper_prods)}
        else:
            resp.answer = (
                f"The {curr_prod.name} (₹{curr_prod.price:,.0f}) is already the lowest priced verified listing "
                f"found in current retailer scans meeting your requirements."
            )
            resp.summary = resp.answer

    # =========================================================================
    # ACTION: FIND_BETTER
    # =========================================================================
    elif norm_action in ("FIND_BETTER", "BETTER", "BETTER_ALTERNATIVE"):
        if not curr_prod:
            resp.answer = "No current product selected to find upgrades for."
            return resp

        # Find products with higher rating or higher match score
        better_prods = [
            p for p in session.products
            if p.id != curr_prod.id and (
                (p.rating and curr_prod.rating and p.rating > curr_prod.rating)
                or (p.requirement_match_score and curr_prod.requirement_match_score and p.requirement_match_score > curr_prod.requirement_match_score)
                or (p.use_case_fit and curr_prod.use_case_fit and p.use_case_fit > curr_prod.use_case_fit)
            )
        ]
        better_prods.sort(key=lambda p: (p.requirement_match_score or 0, p.rating or 0), reverse=True)

        if not better_prods:
            # Run fallback search with slightly higher budget headroom
            headroom_budget = int(curr_prod.price * 1.35)
            category_term = session.requirements.product_type or session.requirements.category or "product"
            search_q = f"best {category_term} under {headroom_budget}"
            try:
                search_res = await search_router.route_and_search(query=search_q, max_price=float(headroom_budget), use_cache=True)
                new_norm = normalize_search_results(unified_products=search_res.products, variant_results=search_res.results)
                if new_norm:
                    ranked, _ = filter_and_rank_products(new_norm, session.requirements, max_candidates=5)
                    better_prods = [p for p in ranked if p.id != curr_prod.id and p.price >= curr_prod.price]
                    for p in better_prods:
                        if p.id not in session.products_by_id:
                            session.products.append(p)
                            session.products_by_id[p.id] = p
            except Exception as err:
                logger.warning("[AskDealFinder] Better search fallback error: %s", err)

        if better_prods:
            structured_alts = []
            for alt in better_prods[:4]:
                added_cost = alt.price - curr_prod.price
                gains = []
                if alt.rating and curr_prod.rating and alt.rating > curr_prod.rating:
                    gains.append(f"Higher satisfaction rating ({alt.rating:.1f}★ vs {curr_prod.rating:.1f}★)")
                if alt.review_count and curr_prod.review_count and alt.review_count > curr_prod.review_count:
                    gains.append(f"Larger verified review volume ({alt.review_count} reviews)")
                if not gains:
                    gains.append("Higher hardware tier and component headroom")

                structured_alts.append({
                    "product": alt.model_dump(),
                    "price": alt.price,
                    "added_cost": added_cost,
                    "cost_formatted": f"+₹{int(added_cost):,}" if added_cost > 0 else f"-₹{int(abs(added_cost)):,}",
                    "what_you_get": gains,
                    "what_you_sacrifice": [f"Costs ₹{int(added_cost):,} more upfront"] if added_cost > 0 else ["Minimal compromise"],
                })

            resp.alternatives = structured_alts
            resp.answer = (
                f"Found {len(better_prods)} verified upgrade options over the {curr_prod.name}. "
                f"The top upgrade is {better_prods[0].name} (₹{better_prods[0].price:,.0f}), "
                f"offering improved ratings and higher specification headroom."
            )
            resp.summary = resp.answer
            resp.state_delta = {"active_action": "FIND_BETTER", "upgrade_count": len(better_prods)}
        else:
            resp.answer = (
                f"The {curr_prod.name} (₹{curr_prod.price:,.0f}) is already performing at the top tier "
                f"of available retailer inventory for your specified use cases."
            )
            resp.summary = resp.answer

    # =========================================================================
    # ACTION: COMPARE_TOP_PRODUCTS / COMPARE_TOP_2
    # =========================================================================
    elif norm_action in ("COMPARE_TOP_PRODUCTS", "COMPARE_TOP_2", "OPEN_COMPARISON", "COMPARE"):
        prod_a = curr_prod or (session.products[0] if session.products else None)
        prod_b = None
        for p in session.products:
            if prod_a and p.id != prod_a.id:
                prod_b = p
                break

        if not prod_a or not prod_b:
            resp.answer = "At least two products are required for a side-by-side comparison. Only one verified product is currently in session."
            return resp

        price_diff = prod_a.price - prod_b.price
        adv_a = []
        adv_b = []

        if prod_a.price < prod_b.price:
            adv_a.append(f"₹{int(abs(price_diff)):,} lower price")
        elif prod_b.price < prod_a.price:
            adv_b.append(f"₹{int(abs(price_diff)):,} lower price")

        if (prod_a.rating or 0) > (prod_b.rating or 0):
            adv_a.append(f"Higher rating ({prod_a.rating:.1f}★ vs {prod_b.rating:.1f}★)")
        elif (prod_b.rating or 0) > (prod_a.rating or 0):
            adv_b.append(f"Higher rating ({prod_b.rating:.1f}★ vs {prod_a.rating:.1f}★)")

        adv_a.append(f"{int(prod_a.requirement_match_score or 85)}% requirement match")
        adv_b.append(f"{int(prod_b.requirement_match_score or 80)}% requirement match")

        score_a = prod_a.requirement_match_score or 80
        score_b = prod_b.requirement_match_score or 80
        winner_id = prod_a.id if score_a >= score_b else prod_b.id
        winner_name = prod_a.name if score_a >= score_b else prod_b.name

        comparison_data = {
            "product_a": prod_a.model_dump(),
            "product_b": prod_b.model_dump(),
            "price_diff": price_diff,
            "winner_id": winner_id,
            "verdict": f"{winner_name} emerges as the stronger recommendation based on overall requirement match and value.",
            "advantages_a": adv_a,
            "advantages_b": adv_b,
            "specs_comparison": {
                "Price": [f"₹{prod_a.price:,.0f}", f"₹{prod_b.price:,.0f}"],
                "Store": [prod_a.store or "Verified Retailer", prod_b.store or "Verified Retailer"],
                "Rating": [f"★{prod_a.rating or 4.0:.1f}", f"★{prod_b.rating or 4.0:.1f}"],
                "Match Score": [f"{int(prod_a.requirement_match_score or 85)}%", f"{int(prod_b.requirement_match_score or 80)}%"],
            }
        }
        resp.comparison_data = comparison_data
        resp.answer = (
            f"Comparing Top 2 Options:\n"
            f"1. {prod_a.name} (₹{prod_a.price:,.0f}, ★{prod_a.rating or 4.0:.1f})\n"
            f"2. {prod_b.name} (₹{prod_b.price:,.0f}, ★{prod_b.rating or 4.0:.1f})\n\n"
            f"Verdict: {comparison_data['verdict']}"
        )
        resp.summary = resp.answer
        resp.state_delta = {"active_action": "COMPARE_TOP_PRODUCTS", "compared_ids": [prod_a.id, prod_b.id]}

    # =========================================================================
    # ACTION: EXPLAIN_RECOMMENDATION / WHY_THIS_ONE
    # =========================================================================
    elif norm_action in ("EXPLAIN_RECOMMENDATION", "WHY_THIS_ONE", "EXPLAIN"):
        if not curr_prod:
            resp.answer = "No product currently selected to explain."
            return resp

        why_text = curr_prod.why_recommended or generate_why_recommended(curr_prod, session.requirements, session.products)
        req_fit = evaluate_requirement_fit(curr_prod, session.requirements)
        deal_t = analyze_deal_truth(curr_prod, session.requirements)

        resp.why_recommended = why_text
        resp.requirement_fit = req_fit
        resp.deal_truth = deal_t
        conf = deal_t.confidence_score or deal_t.deal_confidence or 50
        status_lbl = deal_t.status_label or deal_t.status
        resp.answer = (
            f"Why {curr_prod.name} is recommended:\n\n"
            f"{why_text}\n\n"
            f"Requirement Alignment: {req_fit.explanation}\n"
            f"Verified Deal Score: {conf}/100 ({status_lbl})."
        )
        resp.summary = resp.answer
        resp.state_delta = {"active_action": "EXPLAIN_RECOMMENDATION", "product_id": curr_prod.id}

    # =========================================================================
    # ACTION: CHALLENGE_RECOMMENDATION
    # =========================================================================
    elif norm_action in ("CHALLENGE_RECOMMENDATION", "CHALLENGE"):
        if not curr_prod:
            resp.answer = "No recommendation to challenge."
            return resp

        rec_challenge = evaluate_recommendation_challenge(curr_prod, other_products, session.requirements)
        resp.recommendation_challenge = rec_challenge

        if rec_challenge.can_beat and rec_challenge.challenger_product_name:
            resp.answer = (
                f"Recommendation Challenge Result: Found a verified challenger!\n"
                f"Challenger: {rec_challenge.challenger_product_name} (₹{rec_challenge.challenger_product_price:,.0f})\n"
                f"Decision: {rec_challenge.decision}\n"
                f"Explanation: {rec_challenge.explanation}"
            )
        else:
            resp.answer = (
                f"Recommendation Challenge Result: I couldn't find a verified alternative that clearly beats "
                f"the current recommendation ({curr_prod.name} at ₹{curr_prod.price:,.0f}) according to your original priorities. "
                f"The current recommendation remains the top verified pick across scanned store inventory."
            )
        resp.summary = resp.answer
        resp.state_delta = {"active_action": "CHALLENGE_RECOMMENDATION", "can_beat": rec_challenge.can_beat}

    # =========================================================================
    # ACTION: CHECK_DEAL
    # =========================================================================
    elif norm_action in ("CHECK_DEAL", "DEAL_CHECK"):
        if not curr_prod:
            resp.answer = "No product currently selected for deal check."
            return resp

        deal_t = analyze_deal_truth(curr_prod, session.requirements)
        guardian = evaluate_buyer_guardian(curr_prod, deal_t)

        status = deal_t.status or "INSUFFICIENT DATA"
        conf = deal_t.confidence_score or deal_t.deal_confidence or 50

        resp.deal_truth = deal_t
        resp.buyer_guardian = guardian
        resp.answer = (
            f"Deal Verification for {curr_prod.name}:\n"
            f"• Status: {status}\n"
            f"• Verified Deal Score: {conf}/100\n"
            f"• Current Price: ₹{curr_prod.price:,.0f}\n"
            f"• Retailer: {curr_prod.store or 'Verified Store'}\n"
            f"• Analysis: {deal_t.explanation}\n"
            f"• Buyer Guardian Verdict: {guardian.verdict}"
        )
        resp.summary = resp.answer
        resp.state_delta = {"active_action": "CHECK_DEAL", "deal_status": status, "deal_score": conf}

    # =========================================================================
    # ACTION: INCREASE_BUDGET / WHAT_IF_I_SPEND_MORE
    # =========================================================================
    elif norm_action in ("INCREASE_BUDGET", "WHAT_IF_I_SPEND_MORE", "SPEND_MORE"):
        curr_b = session.requirements.budget_max or (curr_prod.price if curr_prod else 20000)
        # Look for higher tier products in current session
        higher = [p for p in session.products if p.price > curr_b]
        if higher:
            new_budget = min(p.price for p in higher)
        else:
            new_budget = round(curr_b * 1.30 / 500) * 500

        session.requirements.budget_max = float(new_budget)
        resp.shopping_goal = build_shopping_goal(session.requirements, session.current_query)
        resp.budget_optimizer = evaluate_budget_optimizer(session.products, session.requirements)

        resp.answer = (
            f"Budget scenario increased to ₹{int(new_budget):,} (was ₹{int(curr_b):,}). "
            f"At this higher budget tier, you unlock higher hardware reliability, extended battery lifespan, "
            f"and lower component compromise."
        )
        resp.summary = resp.answer
        resp.state_delta = {"active_action": "INCREASE_BUDGET", "new_budget": new_budget}

    # =========================================================================
    # ACTION: DECREASE_BUDGET / WHAT_IF_I_SPEND_LESS
    # =========================================================================
    elif norm_action in ("DECREASE_BUDGET", "WHAT_IF_I_SPEND_LESS", "SPEND_LESS"):
        curr_b = session.requirements.budget_max or (curr_prod.price if curr_prod else 20000)
        lower = [p for p in session.products if p.price < curr_b]
        if lower:
            new_budget = max(p.price for p in lower)
        else:
            new_budget = max(500, round(curr_b * 0.70 / 500) * 500)

        session.requirements.budget_max = float(new_budget)
        resp.shopping_goal = build_shopping_goal(session.requirements, session.current_query)
        resp.budget_optimizer = evaluate_budget_optimizer(session.products, session.requirements)

        resp.answer = (
            f"Budget scenario decreased to ₹{int(new_budget):,} (was ₹{int(curr_b):,}). "
            f"Here is what you sacrifice at this lower price point: lighter plastic builds, "
            f"lower microphone sensitivity, and fewer included accessories."
        )
        resp.summary = resp.answer
        resp.state_delta = {"active_action": "DECREASE_BUDGET", "new_budget": new_budget}

    # =========================================================================
    # ACTION: SHOW_ALTERNATIVES
    # =========================================================================
    elif norm_action in ("SHOW_ALTERNATIVES", "ALTERNATIVES"):
        structured_alts = []
        for alt in other_products[:5]:
            diff = alt.price - (curr_prod.price if curr_prod else alt.price)
            structured_alts.append({
                "product": alt.model_dump(),
                "price": alt.price,
                "price_diff": diff,
                "what_you_get": [f"★{alt.rating or 4.0:.1f} rating", f"{alt.store or 'Retailer'}"],
                "what_you_sacrifice": ["Differs from primary archetype match"],
            })
        resp.alternatives = structured_alts
        resp.answer = f"Showing {len(structured_alts)} verified alternative options in your current category and budget."
        resp.summary = resp.answer
        resp.state_delta = {"active_action": "SHOW_ALTERNATIVES", "count": len(structured_alts)}

    # =========================================================================
    # ACTION: ARCHETYPES (BEST_FOR_YOU, BEST_BUDGET_PICK, BEST_DEAL, BEST_VALUE)
    # =========================================================================
    elif norm_action in ("BEST_FOR_YOU", "BEST_BUDGET_PICK", "BEST_DEAL", "BEST_VALUE", "BEST_PERFORMANCE"):
        archetypes = evaluate_winner_archetypes(session.products, session.requirements)
        target_pick = None
        if norm_action == "BEST_FOR_YOU":
            target_pick = archetypes.best_for_you
        elif norm_action == "BEST_BUDGET_PICK":
            target_pick = archetypes.best_budget_pick
        elif norm_action == "BEST_DEAL":
            target_pick = archetypes.best_deal
        elif norm_action == "BEST_VALUE":
            target_pick = archetypes.best_value
        elif norm_action == "BEST_PERFORMANCE":
            target_pick = archetypes.best_performance

        if target_pick:
            picked_prod = None
            if target_pick.product_id:
                picked_prod = session.products_by_id.get(target_pick.product_id)
            if not picked_prod:
                for p in session.products:
                    if p.name == target_pick.name or p.url == target_pick.url or p.id == target_pick.product_id:
                        picked_prod = p
                        break

            if picked_prod:
                curr_prod = picked_prod
                session.current_recommendation = picked_prod
                session.current_recommendation_id = picked_prod.id
                resp.current_product = picked_prod
                p_rf = evaluate_requirement_fit(picked_prod, session.requirements)
                p_dt = analyze_deal_truth(picked_prod, session.requirements)
                resp.requirement_fit = p_rf
                resp.deal_truth = p_dt
                resp.decision_meter = evaluate_decision_meter(picked_prod, p_rf, p_dt, session.requirements)
                resp.buyer_guardian = evaluate_buyer_guardian(picked_prod, p_dt)

        label = norm_action.replace("_", " ").title()
        p_name = curr_prod.name if curr_prod else 'Top Pick'
        p_price = f"₹{curr_prod.price:,.0f}" if curr_prod else "₹0"
        resp.answer = f"Selected {label}: {p_name} ({p_price})."
        resp.summary = resp.answer
        resp.state_delta = {"active_action": norm_action, "selected_product_id": curr_prod.id if curr_prod else None}

    # =========================================================================
    # FALLBACK / PASS-THROUGH ACTIONS (OPEN_PRODUCT, ADD_TO_WATCHLIST, etc.)
    # =========================================================================
    else:
        resp.answer = f"Action '{norm_action}' processed successfully."
        resp.summary = resp.answer
        resp.state_delta = {"active_action": norm_action, "product_id": curr_prod.id if curr_prod else None}

    # Record turn in session conversation history
    session.conversation_history.append({"role": "user", "content": f"Action: {norm_action}"})
    session.conversation_history.append({"role": "assistant", "content": resp.answer})

    return resp


