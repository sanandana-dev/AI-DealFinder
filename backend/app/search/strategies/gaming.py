"""
Gaming Category Strategy.
Targets Amazon, Flipkart, Croma, Reliance Digital.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .base import BaseCategoryStrategy
from ...models import VariantResult
from ..intent import QueryIntent
from ...value_ranking import rank_by_value


class GamingStrategy(BaseCategoryStrategy):
    category_slug: str = "gaming"
    category_name: str = "Gaming"
    allowed_stores: List[str] = ["amazon", "flipkart", "croma", "reliancedigital"]
    attributes: List[str] = ["gpu", "cpu", "ram", "refresh_rate", "platform"]

    def extract_attributes(self, query: str) -> Dict[str, Any]:
        lowered = query.lower()
        attrs: Dict[str, Any] = {}

        # Refresh rate
        m_hz = re.search(r"\b(\d{2,3})\s*hz\b", lowered)
        if m_hz:
            attrs["refresh_rate"] = f"{m_hz.group(1)}Hz"

        # Platform
        for plat in ["ps5", "playstation", "xbox", "nintendo switch", "pc"]:
            if plat in lowered:
                attrs["platform"] = plat.upper()
                break

        return attrs

    def rank_results(self, results: List[VariantResult], intent: QueryIntent) -> List[VariantResult]:
        return rank_by_value(results, "gaming")
