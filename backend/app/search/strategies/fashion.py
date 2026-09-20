"""
Fashion Category Strategy.
Targets Amazon, Flipkart, Tata CLiQ, Snapdeal.
Excludes electronics-only retailers like Croma and Reliance Digital.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .base import BaseCategoryStrategy
from ...models import VariantResult
from ..intent import QueryIntent


class FashionStrategy(BaseCategoryStrategy):
    category_slug: str = "fashion"
    category_name: str = "Fashion"
    # Strict store isolation: Fashion is NOT sold on Croma or Reliance Digital
    allowed_stores: List[str] = ["amazon", "flipkart", "tatacliq", "snapdeal"]
    attributes: List[str] = ["brand", "gender", "size", "color", "material", "fit"]

    def extract_attributes(self, query: str) -> Dict[str, Any]:
        lowered = query.lower()
        attrs: Dict[str, Any] = {}

        # Gender
        if re.search(r"\b(men|mens|male|boys)\b", lowered):
            attrs["gender"] = "Men"
        elif re.search(r"\b(women|womens|female|girls|ladies)\b", lowered):
            attrs["gender"] = "Women"
        elif re.search(r"\b(kids|children|baby)\b", lowered):
            attrs["gender"] = "Kids"

        # Fit
        for fit in ["oversized", "slim fit", "regular fit", "relaxed", "loose"]:
            if fit in lowered:
                attrs["fit"] = fit.title()
                break

        # Size
        m_size = re.search(r"\bsize\s*([smlxl]{1,4}|\d{1,2})\b", lowered)
        if m_size:
            attrs["size"] = m_size.group(1).upper()

        return attrs
