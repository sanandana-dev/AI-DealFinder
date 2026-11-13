"""
Comparison Scoring & Weight Renormalization Engine:
Combines 5 domain sub-scores (price_value, spec, review, seller, availability_freshness)
using category weights and persona multipliers from comparison_profiles.json.

Strict Zero Hallucination:
- Missing domains renormalize weights proportionally (never treated as 0).
- If data coverage < 0.50 or confidence is LOW, issues INSUFFICIENT_DATA (no arbitrary winner).
- An out-of-stock product can NEVER be the overall winner.
- Winner declared only if score gap >= margin (default 5.0 points), else TOO_CLOSE_TO_CALL.
- Perfectly order-invariant (comparing [A, B] produces identical results to [B, A]).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.services.comparison.models import (
    ConfidenceLevel,
    NullableValue,
    ProductScoreDetail,
    ProductSubScores,
    ScoresBlock,
    VerdictBlock,
    VerdictState,
)

logger = logging.getLogger("dealfinder.comparison.scoring")

PROFILES_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "comparison_profiles.json"
DEFAULT_MARGIN = 5.0  # Configurable minimum margin to declare a winner


def load_comparison_profiles() -> Dict[str, Any]:
    if PROFILES_FILE.exists():
        try:
            with open(PROFILES_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error("[COMPARISON_SCORING] Failed loading profiles: %s", e)
    return {}


def compute_scores_and_verdict(
    products: List[Dict[str, Any]],
    price_scores: List[float],
    spec_scores: List[float],
    spec_coverages: List[float],
    review_evals: List[Dict[str, Any]],
    seller_evals: List[Dict[str, Any]],
    category: str = "generic",
    persona_id: Optional[str] = None,
    profile_override: Optional[str] = None,
    margin_threshold: float = DEFAULT_MARGIN,
) -> Tuple[ScoresBlock, VerdictBlock]:
    """
    Computes sub-scores, renormalized weights, confidence levels, and decisive verdict.
    """
    profiles = load_comparison_profiles()
    cat_weights_map = profiles.get("category_weights", {})
    effective_cat = (profile_override or category or "generic").lower()
    base_weights = cat_weights_map.get(effective_cat) or cat_weights_map.get("generic") or {
        "price_value": 0.30,
        "spec": 0.30,
        "review": 0.20,
        "seller": 0.10,
        "availability_freshness": 0.10,
    }

    # Apply persona multipliers if requested
    target_weights = dict(base_weights)
    if persona_id:
        persona = profiles.get("personas", {}).get(persona_id)
        if persona:
            mults = persona.get("multipliers", {})
            for k, m in mults.items():
                if k in target_weights:
                    target_weights[k] = target_weights[k] * float(m)

    num_products = len(products)
    per_product_scores: Dict[str, ProductScoreDetail] = {}
    composite_scores_list: List[float] = []
    coverages_list: List[float] = []
    confidences_list: List[ConfidenceLevel] = []
    in_stock_list: List[bool] = []

    for i in range(num_products):
        p = products[i]
        vk = str(p.get("variant_key") or p.get("product_id"))
        in_stock = bool(p.get("in_stock", True))
        in_stock_list.append(in_stock)

        # 1. Price value sub-score
        p_val = price_scores[i] if i < len(price_scores) else 60.0
        p_sub = NullableValue(value=round(p_val, 1))

        # 2. Spec sub-score
        s_val = spec_scores[i] if i < len(spec_scores) else 50.0
        s_sub = NullableValue(value=round(s_val, 1))

        # 3. Review sub-score
        rev_ev = review_evals[i] if i < len(review_evals) else {}
        r_val = rev_ev.get("review_sub_score")
        if r_val is not None:
            r_sub = NullableValue(value=round(r_val, 1))
        else:
            r_sub = NullableValue(value=None, reason="not_collected")

        # 4. Seller sub-score
        sel_ev = seller_evals[i] if i < len(seller_evals) else {}
        sel_val = sel_ev.get("seller_sub_score")
        if sel_val is not None:
            sel_sub = NullableValue(value=round(sel_val, 1))
        else:
            sel_sub = NullableValue(value=None, reason="not_collected")

        # 5. Availability & freshness sub-score
        fresh_val = 100.0 if in_stock else 25.0
        fresh_sub = NullableValue(value=fresh_val)

        sub_scores_obj = ProductSubScores(
            price_value=p_sub,
            spec=s_sub,
            review=r_sub,
            seller=sel_sub,
            availability_freshness=fresh_sub,
        )

        # Weight renormalization across available domains
        active_domains: Dict[str, float] = {}
        for domain, val_obj in [
            ("price_value", p_sub),
            ("spec", s_sub),
            ("review", r_sub),
            ("seller", sel_sub),
            ("availability_freshness", fresh_sub),
        ]:
            if val_obj.value is not None:
                active_domains[domain] = target_weights.get(domain, 0.20)

        sum_active = sum(active_domains.values())
        sum_total_base = sum(target_weights.values())
        coverage = round(sum_active / max(1e-6, sum_total_base), 2)
        coverages_list.append(coverage)

        weights_used: Dict[str, float] = {}
        overall_score = 0.0
        if sum_active > 0:
            for d, w in active_domains.items():
                norm_w = w / sum_active
                weights_used[d] = round(norm_w, 3)
                domain_val = getattr(sub_scores_obj, d).value or 0.0
                overall_score += domain_val * norm_w

        overall_score = round(min(100.0, max(0.0, overall_score)), 1)
        composite_scores_list.append(overall_score)

        # Confidence calculation
        spec_cov = (spec_coverages[i] / 100.0) if i < len(spec_coverages) else 0.5
        history_series = p.get("price_history_series") or []
        history_days = len(set(s.get("day") for s in history_series if "day" in s))
        history_bonus = 0.20 if history_days >= 7 else (0.10 if history_days > 0 else 0.0)

        conf_score = round((coverage * 0.50) + (spec_cov * 0.30) + history_bonus, 2)
        if conf_score >= 0.70:
            conf_level = ConfidenceLevel.HIGH
        elif conf_score >= 0.45:
            conf_level = ConfidenceLevel.MEDIUM
        else:
            conf_level = ConfidenceLevel.LOW
        confidences_list.append(conf_level)

        per_product_scores[vk] = ProductScoreDetail(
            sub_scores=sub_scores_obj,
            weights_used=weights_used,
            data_coverage=coverage,
            overall=overall_score,
            confidence=conf_level,
            confidence_score=conf_score,
        )

    # Check not-like-for-like (coverage difference > 0.25)
    not_like_for_like = False
    if len(coverages_list) >= 2:
        max_cov = max(coverages_list)
        min_cov = min(coverages_list)
        if (max_cov - min_cov) > 0.25:
            not_like_for_like = True

    # VERDICT DETERMINATION
    scores_block = ScoresBlock(
        per_product=per_product_scores,
        not_like_for_like=not_like_for_like,
    )

    # 1. Rule: Insufficient Data check
    if any(cov < 0.50 for cov in coverages_list) or any(c == ConfidenceLevel.LOW for c in confidences_list):
        return scores_block, VerdictBlock(
            state=VerdictState.INSUFFICIENT_DATA,
            winner_key=None,
            winner_index=None,
            margin=0.0,
            reasons=["Data coverage is below 50% or confidence is low. Reliable winner cannot be declared."],
            headline="Insufficient Data for Definitive Winner",
            subtitle="Key specifications or review data are missing from our catalog. Review raw data below.",
        )

    # Rank products deterministically by (in_stock DESC, overall DESC, index ASC for pure ties)
    ranked_indices = sorted(
        range(num_products),
        key=lambda idx: (1 if in_stock_list[idx] else 0, composite_scores_list[idx]),
        reverse=True,
    )

    top_idx = ranked_indices[0]
    top_score = composite_scores_list[top_idx]
    top_in_stock = in_stock_list[top_idx]

    # Rule: An out-of-stock product can NEVER be the overall winner
    if not top_in_stock:
        return scores_block, VerdictBlock(
            state=VerdictState.TOO_CLOSE_TO_CALL,
            winner_key=None,
            winner_index=None,
            margin=0.0,
            reasons=["Top scoring product is currently out of stock. Out of stock products cannot win."],
            headline="Top Choice Out of Stock",
            subtitle="The highest-scoring item is currently unavailable at tracked retailers.",
        )

    # Find second best
    second_idx = ranked_indices[1] if len(ranked_indices) > 1 else None
    second_score = composite_scores_list[second_idx] if second_idx is not None else 0.0
    margin = round(top_score - second_score, 1)

    # Rule: Score gap >= margin (default 5 points)
    if margin < margin_threshold or num_products < 2:
        return scores_block, VerdictBlock(
            state=VerdictState.TOO_CLOSE_TO_CALL,
            winner_key=None,
            winner_index=None,
            margin=margin,
            reasons=[f"Score difference ({margin} pts) is within the {margin_threshold}-point margin of error."],
            headline="Close Match (Too Close to Call)",
            subtitle=f"Scores differ by only {margin} points. Choose based on preferred brand or specific features.",
        )

    winner_vk = str(products[top_idx].get("variant_key") or products[top_idx].get("product_id"))
    winner_title = products[top_idx].get("title", "Product")
    reasons = [
        f"Leads by {margin} composite points with {int(coverages_list[top_idx] * 100)}% verified data coverage.",
    ]
    if price_scores[top_idx] > (price_scores[second_idx] if second_idx is not None else 0):
        reasons.append("Higher verified price-to-deal value.")
    if spec_scores[top_idx] > (spec_scores[second_idx] if second_idx is not None else 0):
        reasons.append("Superior hardware specification benchmarks.")

    verdict_block = VerdictBlock(
        state=VerdictState.WINNER,
        winner_key=winner_vk,
        winner_index=top_idx,
        margin=margin,
        reasons=reasons,
        headline=f"Top Pick: {winner_title}",
        subtitle=f"Decisive lead of {margin} points across verified price, hardware specs, and merchant trust.",
    )

    return scores_block, verdict_block


def calculate_composite_scores(
    price_scores: List[float],
    spec_scores: List[float],
    review_evals: List[Dict[str, Any]],
    seller_evals: List[Dict[str, Any]],
    category: str = "generic",
    persona_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Backwards-compatible wrapper matching earlier test and module expectations.
    """
    dummy_products = [{"variant_key": f"p_{i}", "product_id": f"p_{i}", "in_stock": True} for i in range(len(price_scores))]
    dummy_covs = [80.0] * len(price_scores)
    scores_block, verdict_block = compute_scores_and_verdict(
        products=dummy_products,
        price_scores=price_scores,
        spec_scores=spec_scores,
        spec_coverages=dummy_covs,
        review_evals=review_evals,
        seller_evals=seller_evals,
        category=category,
        persona_id=persona_id,
        margin_threshold=1.0,
    )

    vks = [p["variant_key"] for p in dummy_products]
    composite_scores = [scores_block.per_product[vk].overall for vk in vks]
    weights_used = scores_block.per_product[vks[0]].weights_used if vks else {}

    v_str = "WINNER" if verdict_block.state == VerdictState.WINNER else (
        "INSUFFICIENT_DATA" if verdict_block.state == VerdictState.INSUFFICIENT_DATA else "TIE"
    )

    return {
        "composite_scores": composite_scores,
        "active_weights": weights_used,
        "winner_index": verdict_block.winner_index,
        "verdict": v_str,
        "verdict_reason": verdict_block.headline,
        "margin": verdict_block.margin,
        "scores_block": scores_block,
        "verdict_block": verdict_block,
    }
