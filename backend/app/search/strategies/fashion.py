"""
Fashion Category Strategy.
Implements multi-tier source routing:
- Tier 1: Myntra + AJIO (Primary Fashion sources)
- Tier 2: Amazon + Flipkart + Meesho (Secondary sources)
Controls controlled execution, attribute extraction, and fashion relevance ranking.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .base import BaseCategoryStrategy
from ...models import VariantResult
from ..intent import QueryIntent

FASHION_COLORS = [
    "black", "white", "blue", "navy", "red", "green", "grey", "gray",
    "yellow", "pink", "brown", "beige", "purple", "maroon", "orange",
    "olive", "cream", "charcoal", "teal", "mustard"
]


class FashionStrategy(BaseCategoryStrategy):
    category_slug: str = "fashion"
    category_name: str = "Fashion"

    # Store priorities
    allowed_stores: List[str] = ["myntra", "ajio", "amazon", "flipkart", "meesho", "tatacliq", "snapdeal"]
    tier_1_stores: List[str] = ["myntra", "ajio"]
    tier_2_stores: List[str] = ["amazon", "flipkart", "meesho"]
    min_tier_1_quality_results: int = 3

    attributes: List[str] = ["brand", "gender", "size", "color", "material", "fit", "style", "product_type"]

    def is_tier_1_sufficient(self, results: List[VariantResult], intent: Any) -> bool:
        """
        Evaluate if Tier 1 returned at least `min_tier_1_quality_results` products
        that genuinely meet the user's gender, product type, and budget constraints.
        """
        if not results:
            return False

        req_gender = getattr(intent, "gender", None) or (getattr(intent, "fashion_attributes", {}) or {}).get("gender")
        req_type = getattr(intent, "requested_product_type", None)
        max_p = getattr(intent, "max_price", None)

        valid_count = 0
        for r in results:
            best = getattr(r, "best_offer", None)
            if not best or not best.offer:
                continue
            price = best.offer.final_price
            if max_p and price > max_p * 1.02:
                continue

            title_lower = (best.offer.source_title or "").lower()
            specs_pt = getattr(r.specs, "product_type", None)
            specs_gender = getattr(r.specs, "gender", None)

            # Check gender collision
            if req_gender and req_gender in ("men", "male"):
                if "women" in title_lower or "girls" in title_lower or "ladies" in title_lower or specs_gender == "women":
                    continue
            elif req_gender and req_gender in ("women", "female"):
                if re.search(r"\b(men|boys)\b", title_lower) and not re.search(r"\bwomen\b", title_lower):
                    continue

            # Check product type match
            if req_type and specs_pt and specs_pt != req_type:
                continue

            matching_offers = len(getattr(r, "all_offers", [])) or 1
            valid_count += matching_offers

        return valid_count >= self.min_tier_1_quality_results

    def extract_attributes(self, query: str) -> Dict[str, Any]:
        lowered = query.lower()
        attrs: Dict[str, Any] = {}

        # Gender
        if re.search(r"\b(kids|children|baby|boys?|girls?|infant|toddler)\b", lowered):
            attrs["gender"] = "Kids"
        elif re.search(r"\b(men|men's|mens|male|gentleman)\b", lowered):
            attrs["gender"] = "Men"
        elif re.search(r"\b(women|women's|womens|female|ladies|lady)\b", lowered):
            attrs["gender"] = "Women"
        elif re.search(r"\b(unisex)\b", lowered):
            attrs["gender"] = "Unisex"

        # Fit
        for fit in ["oversized", "oversize", "slim fit", "regular fit", "relaxed fit", "loose fit", "baggy"]:
            if fit in lowered:
                attrs["fit"] = fit.title()
                break

        # Style
        for style in ["ethnic", "traditional", "party", "formal", "casual", "college", "streetwear"]:
            if style in lowered:
                attrs["style"] = style.title()
                break

        # Color
        for col in FASHION_COLORS:
            if re.search(rf"\b{col}\b", lowered):
                attrs["color"] = col.title()
                break

        # Size
        m_size = re.search(r"\bsize\s*([smlxl]{1,4}|\d{1,2})\b", lowered)
        if m_size:
            attrs["size"] = m_size.group(1).upper()

        return attrs

    def rank_results(self, results: List[VariantResult], intent: Any) -> List[VariantResult]:
        """
        Rank fashion results with priority on requirement match:
        1. Gender match (strict)
        2. Product type match (strict)
        3. Color and fit/style match (high)
        4. Budget compliance (strict)
        5. Source priority (soft bonus for Myntra/AJIO)
        6. Deal score & discount (value factor)
        """
        req_gender = (getattr(intent, "gender", None) or (getattr(intent, "fashion_attributes", {}) or {}).get("gender") or "").lower()
        req_type = (getattr(intent, "requested_product_type", None) or "").lower()
        req_color = (getattr(intent, "color", None) or (getattr(intent, "fashion_attributes", {}) or {}).get("color") or "").lower()
        req_fit = (getattr(intent, "fit", None) or (getattr(intent, "fashion_attributes", {}) or {}).get("fit") or "").lower()
        req_style = (getattr(intent, "style", None) or (getattr(intent, "fashion_attributes", {}) or {}).get("style") or "").lower()
        max_p = getattr(intent, "max_price", None)
        req_age_min = getattr(intent, "age_min", None)
        req_age_max = getattr(intent, "age_max", None)

        def _fashion_score(r: VariantResult) -> tuple:
            best = getattr(r, "best_offer", None)
            if not best or not best.offer:
                return (-999, 0, 0, 0)

            title_lower = (best.offer.source_title or "").lower()
            store_id = (best.offer.store_id or "").lower()
            specs_pt = (getattr(r.specs, "product_type", "") or "").lower()
            specs_gender = (getattr(r.specs, "gender", "") or "").lower()
            price = best.offer.final_price

            score = 100.0

            # 1. Gender Match
            if req_gender:
                if req_gender in ("men", "male"):
                    if "women" in title_lower or "ladies" in title_lower or "girls" in title_lower or specs_gender == "women":
                        score -= 60.0
                    elif re.search(r"\b(men|men's|mens|male|gentleman)\b", title_lower) or specs_gender == "men":
                        score += 15.0
                elif req_gender in ("women", "female"):
                    if re.search(r"\b(men|men's|mens|male)\b", title_lower) and not re.search(r"\bwomen\b", title_lower):
                        score -= 60.0
                    elif re.search(r"\b(women|women's|womens|ladies|kurti|saree|dress)\b", title_lower) or specs_gender == "women":
                        score += 15.0
                elif req_gender in ("kids", "children", "baby", "boy", "boys", "girl", "girls"):
                    if re.search(r"\b(men|women|ladies|gentleman)\b", title_lower) and not re.search(r"\b(kids|boys?|girls?|child)\b", title_lower):
                        score -= 60.0
                    elif re.search(r"\b(kids|boys?|girls?|children|baby)\b", title_lower) or specs_gender == "kids":
                        score += 15.0

            # 1b. Age Range Match (for kids fashion)
            if req_age_min is not None or req_age_max is not None:
                specs_age_min = getattr(r.specs, "fashion_age_min", None)
                specs_age_max = getattr(r.specs, "fashion_age_max", None)
                if specs_age_min is not None and specs_age_max is not None:
                    q_min = req_age_min if req_age_min is not None else req_age_max
                    q_max = req_age_max if req_age_max is not None else req_age_min
                    # Overlap check
                    if max(q_min, specs_age_min) <= min(q_max, specs_age_max):
                        score += 20.0
                    else:
                        score -= 40.0

            # 2. Product Type Match
            if req_type:
                if specs_pt:
                    if specs_pt == req_type:
                        score += 20.0
                    else:
                        score -= 50.0
                else:
                    # Check title keywords
                    clean_type = req_type.replace("_", "")
                    if clean_type in title_lower.replace("-", "").replace(" ", ""):
                        score += 15.0
                    else:
                        score -= 25.0

            # 3. Fit & Style Match
            if req_fit:
                if req_fit in title_lower:
                    score += 15.0
            if req_style:
                if req_style in title_lower:
                    score += 10.0

            # 4. Color Match
            if req_color:
                if req_color in title_lower or (r.specs.color and req_color in r.specs.color.lower()):
                    score += 15.0

            # 5. Budget Fit
            if max_p:
                if price <= max_p:
                    score += 10.0
                elif price <= max_p * 1.02:
                    score += 0.0
                else:
                    score -= 40.0

            # 6. Source Priority (Soft Tie-Breaker: Myntra/AJIO receive small bonus)
            if store_id in ("myntra", "ajio"):
                score += 8.0
            elif store_id in ("amazon_in", "flipkart"):
                score += 4.0
            elif store_id == "meesho":
                score += 2.0

            # 7. Deal score factor
            deal_sc = getattr(best, "deal_score", None) or 50.0

            # Store the computed requirement match score on the offer
            best.requirement_match_score = max(0.0, min(100.0, score))

            in_stock = 1 if getattr(best.offer.availability, "value", str(best.offer.availability)) == "in_stock" else 0
            return (in_stock, score, deal_sc, -price)

        return sorted(results, key=_fashion_score, reverse=True)
