"""
Sports & Fitness Category Strategy.
Targets Amazon, Flipkart.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .base import BaseCategoryStrategy


class SportsFitnessStrategy(BaseCategoryStrategy):
    category_slug: str = "sports-fitness"
    category_name: str = "Sports & Fitness"
    allowed_stores: List[str] = ["amazon", "flipkart"]
    attributes: List[str] = ["sport", "equipment_type", "size", "weight"]

    def extract_attributes(self, query: str) -> Dict[str, Any]:
        lowered = query.lower()
        attrs: Dict[str, Any] = {}

        for sport in ["running", "cycling", "cricket", "badminton", "football", "gym", "yoga", "swimming"]:
            if sport in lowered:
                attrs["sport"] = sport.title()
                break

        m_wt = re.search(r"\b(\d+)\s*(?:kg|lbs)\b", lowered)
        if m_wt:
            attrs["weight"] = m_wt.group(0).lower()

        return attrs
