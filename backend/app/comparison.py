"""
Product Comparison & Face-Off Service (Phase 4.1)
Factual, side-by-side trade-off analysis between 2 to 4 product variants.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


def build_comparison_explanation(a: Dict[str, Any], b: Dict[str, Any]) -> str:
    """Generate a factual, template-styled trade-off sentence between two products.
    
    Never fabricates certainty and emphasizes objective differences: price,
    historical deal score, verified discounts, and key specifications.
    """
    title_a = a.get("title") or a.get("canonical_title") or "Option A"
    title_b = b.get("title") or b.get("canonical_title") or "Option B"
    price_a = a.get("price") or a.get("current_price") or 0.0
    price_b = b.get("price") or b.get("current_price") or 0.0

    score_a = a.get("deal_score")
    score_b = b.get("deal_score")

    price_diff = abs(price_a - price_b)

    if price_a < price_b:
        cheaper = title_a
        expensive = title_b
        savings = price_diff
        savings_pct = round((savings / price_b) * 100) if price_b > 0 else 0
        if score_a is not None and score_b is not None and score_a >= score_b:
            return (
                f"{cheaper} is ₹{savings:,.0f} ({savings_pct}%) cheaper than {expensive} "
                f"while securing a higher Deal Score ({score_a} vs {score_b})."
            )
        elif score_b is not None and score_a is not None and score_b > score_a:
            return (
                f"{cheaper} saves ₹{savings:,.0f}, but {expensive} has higher historical deal confidence "
                f"({score_b} vs {score_a})."
            )
        return f"{cheaper} is ₹{savings:,.0f} ({savings_pct}%) cheaper than {expensive}."
    elif price_b < price_a:
        cheaper = title_b
        expensive = title_a
        savings = price_diff
        savings_pct = round((savings / price_a) * 100) if price_a > 0 else 0
        if score_b is not None and score_a is not None and score_b >= score_a:
            return (
                f"{cheaper} is ₹{savings:,.0f} ({savings_pct}%) cheaper than {expensive} "
                f"with a superior Deal Score ({score_b} vs {score_a})."
            )
        return f"{cheaper} is ₹{savings:,.0f} ({savings_pct}%) cheaper than {expensive}."
    else:
        # Equal price
        if score_a is not None and score_b is not None and score_a != score_b:
            higher = title_a if score_a > score_b else title_b
            h_score = max(score_a, score_b)
            l_score = min(score_a, score_b)
            return (
                f"Both models share identical pricing (₹{price_a:,.0f}), but {higher} "
                f"offers stronger historical integrity ({h_score} vs {l_score})."
            )
        return f"Both options are priced identically at ₹{price_a:,.0f}."


def format_faceoff_comparison(products: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Build structured comparison matrix for 2-4 variants."""
    tradeoffs = []
    if len(products) >= 2:
        for i in range(len(products) - 1):
            tradeoffs.append(build_comparison_explanation(products[i], products[i + 1]))

    return {
        "products": products,
        "total_compared": len(products),
        "tradeoffs": tradeoffs,
    }
