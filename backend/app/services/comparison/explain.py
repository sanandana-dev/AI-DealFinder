"""
Comparison Explanation & Transparency Engine:
Synthesizes honest verdict rationales, data transparency disclosures, and confidence audits.
Strictly follows Zero Hallucination: missing fields are transparently accounted for.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def build_verdict_explanation(
    products: List[Dict[str, Any]],
    scoring_result: Dict[str, Any],
    diffs: List[Dict[str, Any]],
    price_evals: List[Dict[str, Any]],
    spec_eval: Dict[str, Any],
    review_evals: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Builds the user-facing verdict summary, highlight bullet points,
    and the comprehensive Data Transparency audit.
    """
    winner_idx = scoring_result.get("winner_index")
    verdict = scoring_result.get("verdict")
    margin = scoring_result.get("margin", 0.0)

    if verdict == "WINNER" and winner_idx is not None:
        winner = products[winner_idx]
        headline = f"Top Pick: {winner['title']}"
        subtitle = f"Leads by {margin} composite points across verified pricing and specifications."
    elif verdict == "TIE":
        headline = "Close Match (Virtual Tie)"
        subtitle = "Products are within 1.0 point of each other. Choose based on brand or specific feature preferences."
    else:
        headline = "Insufficient Data to Declare a Definitive Winner"
        subtitle = "Critical specifications or ratings are missing from our index. Review raw specs below."

    # Highlight bullets
    highlights = []
    for d in diffs[:3]:
        highlights.append(d["summary"])

    # Data Transparency Audit
    audit_per_product = []
    for idx, p in enumerate(products):
        pe = price_evals[idx]
        re = review_evals[idx]
        spec_cov = spec_eval["spec_coverages"][idx] if idx < len(spec_eval["spec_coverages"]) else 0

        verified_points = []
        missing_points = []

        # Price verification
        if pe.get("history_depth", {}).get("sufficient"):
            verified_points.append(f"Price history verified ({pe['history_depth']['observed_days']} days tracked)")
        else:
            missing_points.append("Longitudinal price history (< 7 days observed)")

        # MRP verification
        if pe.get("fake_discount_detected"):
            verified_points.append("Price trap detected: inflated reference MRP")
        else:
            verified_points.append("MRP verified against store baselines")

        # Specs
        if spec_cov >= 50.0:
            verified_points.append(f"Hardware specifications ({spec_cov}% schema coverage)")
        else:
            missing_points.append(f"Detailed hardware specs ({spec_cov}% coverage)")

        # Ratings
        if re.get("has_rating"):
            verified_points.append(f"Marketplace rating ({re['rating']}★ from {re.get('rating_count') or 0} buyers)")
        else:
            missing_points.append("Customer reviews not indexed")

        audit_per_product.append({
            "product_id": p["product_id"],
            "title": p["title"],
            "verified_attributes": verified_points,
            "missing_attributes": missing_points,
            "data_confidence_score": round((spec_cov * 0.5) + (30 if pe.get('history_depth', {}).get('sufficient') else 10) + (20 if re.get('has_rating') else 0), 1),
        })

    return {
        "verdict": verdict,
        "headline": headline,
        "subtitle": subtitle,
        "highlights": highlights,
        "data_transparency_audit": audit_per_product,
    }

