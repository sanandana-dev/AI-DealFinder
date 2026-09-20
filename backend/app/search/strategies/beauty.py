"""
Beauty Category Strategy.
Targets Amazon, Flipkart, Tata CLiQ.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .base import BaseCategoryStrategy


class BeautyStrategy(BaseCategoryStrategy):
    category_slug: str = "beauty"
    category_name: str = "Beauty"
    allowed_stores: List[str] = ["amazon", "flipkart", "tatacliq"]
    attributes: List[str] = ["brand", "skin_type", "volume", "formulation"]

    def extract_attributes(self, query: str) -> Dict[str, Any]:
        lowered = query.lower()
        attrs: Dict[str, Any] = {}

        # Skin type
        for st in ["oily", "dry", "sensitive", "combination", "all skin types"]:
            if st in lowered:
                attrs["skin_type"] = st.title()
                break

        # Volume / Weight
        m_vol = re.search(r"\b(\d+)\s*(?:ml|gm|g|oz)\b", lowered)
        if m_vol:
            attrs["volume"] = m_vol.group(0).lower()

        return attrs
