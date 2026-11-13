"""
DealFinder Comparison Engine Package
Decision-First Multi-Product Comparison Service.
SLA: p95 < 300ms from local DB indices; no live network calls during comparison.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.services.comparison.differences import generate_key_differences
from app.services.comparison.loader import load_comparison_bundle
from app.services.comparison.marginal_value import analyze_marginal_value
from app.services.comparison.models import (
    ComparisonResponse,
    DataGapItem,
    ProductComparisonSummary,
    StoreOfferLadderItem,
)
from app.services.comparison.personas import evaluate_all_personas
from app.services.comparison.price_intel import (
    build_price_comparison_block,
    evaluate_product_pricing,
    evaluate_single_product_pricing,
)
from app.services.comparison.review_intel import evaluate_product_reviews
from app.services.comparison.scoring import compute_scores_and_verdict
from app.services.comparison.seller_intel import evaluate_seller_and_policy
from app.services.comparison.spec_compare import compare_product_specs

logger = logging.getLogger("dealfinder.comparison")

# Short-TTL in-memory cache for comparison results: (sorted_keys_tuple, persona, profile) -> (timestamp, response)
_COMPARISON_CACHE: Dict[Tuple[Tuple[str, ...], str, str], Tuple[float, ComparisonResponse]] = {}
CACHE_TTL_SECONDS = 60.0


def compare_products(
    keys: List[str],
    persona: Optional[str] = None,
    profile: Optional[str] = None,
) -> ComparisonResponse:
    """
    Main Comparison Entrypoint:
    Loads, scores, compares, and explains 2 to 4 products.
    """
    cleaned_keys = [k.strip() for k in keys if k and k.strip()]
    cache_key = (tuple(sorted(cleaned_keys)), persona or "", profile or "")

    # Check cache
    now = time.time()
    if cache_key in _COMPARISON_CACHE:
        ts, cached_resp = _COMPARISON_CACHE[cache_key]
        if (now - ts) < CACHE_TTL_SECONDS:
            return cached_resp

    bundle = load_comparison_bundle(cleaned_keys)
    items = bundle.get("items", [])
    per_key_errors = bundle.get("per_key_errors", [])

    if len(items) < 2:
        err_msg = "At least 2 valid products are required for comparison."
        if per_key_errors:
            err_msg += f" Errors: {', '.join(e['message'] for e in per_key_errors)}"
        return ComparisonResponse(
            success=False,
            generated_at=datetime.utcnow().isoformat(),
            category="generic",
            products=[],
            price=None,
            specs=None,
            scores=None,
            verdict=None,
            marginal_value=None,
            error=err_msg,
            per_key_errors=per_key_errors,
        )

    primary_category = bundle.get("primary_category", "generic")

    # 1. Price Intelligence
    price_block, relative_price_scores = build_price_comparison_block(items)
    price_evals = [evaluate_product_pricing(it) for it in items]

    # 2. Review & Rating Intelligence
    review_evals = [evaluate_product_reviews(it) for it in items]

    # 3. Seller & Trust Intelligence
    seller_evals = [evaluate_seller_and_policy(it) for it in items]

    # 4. Specification Comparison
    spec_block, spec_scores = compare_product_specs(items, category=primary_category)
    spec_coverages = [cov * 100.0 for cov in spec_block.coverages]

    # 5. Composite Scoring & Verdict
    scores_block, verdict_block = compute_scores_and_verdict(
        products=items,
        price_scores=relative_price_scores,
        spec_scores=spec_scores,
        spec_coverages=spec_coverages,
        review_evals=review_evals,
        seller_evals=seller_evals,
        category=primary_category,
        persona_id=persona,
        profile_override=profile,
    )

    # 6. Key Differences
    diffs = generate_key_differences(
        products=items,
        price_evals=price_evals,
        spec_rows=spec_block.rows,
        review_evals=review_evals,
    )

    # 7. Marginal Value Analysis
    composite_scores_list = [
        scores_block.per_product[str(it.get("variant_key") or it.get("product_id"))].overall
        for it in items
    ]
    marginal_val = analyze_marginal_value(
        products=items,
        price_evals=price_evals,
        spec_rows=spec_block.rows,
        scores=composite_scores_list,
        coverages=spec_block.coverages,
    )

    # 8. Personas Evaluation
    personas = evaluate_all_personas(
        products=items,
        price_scores=relative_price_scores,
        spec_scores=spec_scores,
        review_evals=review_evals,
        seller_evals=seller_evals,
        category=primary_category,
        spec_coverages=spec_coverages,
    )

    # 9. Data Gaps Audit
    data_gaps: List[DataGapItem] = []
    for idx, it in enumerate(items):
        vk = str(it.get("variant_key") or it.get("product_id"))
        missing: List[str] = []
        if not review_evals[idx].get("has_rating"):
            missing.append("Customer ratings & reviews not collected")
        if not seller_evals[idx].get("has_seller_data"):
            missing.append("Store seller ratings & policy terms")
        h_days = price_evals[idx].get("history_depth", {}).get("observed_days", 0)
        if h_days < 7:
            missing.append(f"Longitudinal price history ({h_days} days tracked)")
        if spec_coverages[idx] < 60.0:
            missing.append(f"Unindexed technical specs ({int(spec_coverages[idx])}% catalog coverage)")

        if missing:
            data_gaps.append(
                DataGapItem(
                    product_key=vk,
                    product_title=it.get("title", "Product"),
                    missing_fields=missing,
                    impact="Sub-score weights renormalized over available domains to maintain zero hallucination.",
                )
            )

    # 10. Product Summaries
    product_summaries: List[ProductComparisonSummary] = []
    for idx, it in enumerate(items):
        vk = str(it.get("variant_key") or it.get("product_id"))
        is_winner = bool(verdict_block.winner_key == vk)
        score_detail = scores_block.per_product.get(vk)
        overall_score = score_detail.overall if score_detail else 0.0

        b_off = it.get("best_offer")
        best_ladder = b_off if isinstance(b_off, StoreOfferLadderItem) else None

        product_summaries.append(
            ProductComparisonSummary(
                product_id=str(it.get("product_id")),
                variant_key=vk,
                title=it.get("title", "Unnamed Product"),
                brand=it.get("brand"),
                category=it.get("category", primary_category),
                image_url=it.get("image_url"),
                in_stock=bool(it.get("in_stock", True)),
                best_offer=best_ladder,
                all_store_offers=it.get("all_offers", []),
                price_intel=price_evals[idx],
                review_intel=review_evals[idx],
                seller_intel=seller_evals[idx],
                spec_score=spec_scores[idx],
                composite_score=overall_score,
                is_winner=is_winner,
            )
        )

    # Construct final response
    response = ComparisonResponse(
        success=True,
        profile_version="1.0",
        generated_at=datetime.utcnow().isoformat(),
        category=primary_category,
        cross_category_warning=bundle.get("cross_category_warning"),
        products=product_summaries,
        price=price_block,
        specs=spec_block,
        spec_table={
            "total_specs": len(spec_block.rows),
            "rows": [r.dict() if hasattr(r, "dict") else r for r in spec_block.rows],
            "groups": [g.dict() if hasattr(g, "dict") else g for g in spec_block.groups],
        },
        scores=scores_block,
        scoring={
            "composite_scores": composite_scores_list,
            "winner_index": verdict_block.winner_index,
            "verdict": verdict_block.state.value.upper(),
            "margin": verdict_block.margin,
        },
        verdict=verdict_block,
        differences=diffs,
        key_differences=diffs,
        marginal_value=marginal_val,
        personas=personas,
        data_gaps=data_gaps,
        per_key_errors=per_key_errors,
    )

    # Cache response
    _COMPARISON_CACHE[cache_key] = (now, response)
    # Evict oldest if cache exceeds 100 entries
    if len(_COMPARISON_CACHE) > 100:
        oldest = min(_COMPARISON_CACHE.keys(), key=lambda k: _COMPARISON_CACHE[k][0])
        _COMPARISON_CACHE.pop(oldest, None)

    return response
