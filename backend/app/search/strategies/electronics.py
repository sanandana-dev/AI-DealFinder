"""
Electronics Category Strategy.
Targets Amazon, Flipkart, Croma, Reliance Digital, Tata CLiQ.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .base import BaseCategoryStrategy
from ...models import VariantResult
from ..intent import QueryIntent
from ...value_ranking import rank_by_value


class ElectronicsStrategy(BaseCategoryStrategy):
    category_slug: str = "electronics"
    category_name: str = "Electronics"
    allowed_stores: List[str] = ["amazon", "flipkart", "croma", "reliancedigital", "tatacliq"]
    tier_1_stores: List[str] = ["amazon", "flipkart"]
    tier_2_stores: List[str] = ["croma", "reliancedigital", "tatacliq"]
    min_tier_1_quality_results: int = 3
    attributes: List[str] = ["brand", "ram", "storage", "processor", "screen_size", "model"]

    def extract_attributes(self, query: str) -> Dict[str, Any]:
        lowered = query.lower()
        specs: Dict[str, Any] = {}
        # RAM
        m_ram = re.search(r"\b(\d+)\s*(?:gb|tb)\s*ram\b", lowered)
        if m_ram:
            specs["ram"] = f"{m_ram.group(1)}GB"
        # Storage
        m_st = re.search(r"\b(128|256|512)\s*gb\b|\b(1|2)\s*tb\b", lowered)
        if m_st:
            specs["storage"] = m_st.group(0).upper()
        # Screen
        m_sc = re.search(r"\b(\d{1,2}(?:\.\d)?)\s*(?:inch|\")\b", lowered)
        if m_sc:
            specs["screen_size"] = f"{m_sc.group(1)}-inch"
        return specs

    def rank_results(self, results: List[VariantResult], intent: QueryIntent) -> List[VariantResult]:
        # Use value-ranking algorithm for electronics
        cat = intent.subcategory or intent.primary_category or "electronics"
        return rank_by_value(results, cat)
