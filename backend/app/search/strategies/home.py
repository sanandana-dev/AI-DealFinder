"""
Home & Living Category Strategy.
Targets Amazon, Flipkart, Snapdeal.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .base import BaseCategoryStrategy


class HomeLivingStrategy(BaseCategoryStrategy):
    category_slug: str = "home-living"
    category_name: str = "Home & Living"
    allowed_stores: List[str] = ["amazon", "flipkart", "snapdeal"]
    attributes: List[str] = ["room", "material", "dimensions", "type"]

    def extract_attributes(self, query: str) -> Dict[str, Any]:
        lowered = query.lower()
        attrs: Dict[str, Any] = {}
        # Room
        for room in ["living room", "bedroom", "kitchen", "bathroom", "dining"]:
            if room in lowered:
                attrs["room"] = room.title()
                break
        # Material
        for mat in ["wood", "wooden", "sheesham", "cotton", "ceramic", "steel", "glass", "leather"]:
            if mat in lowered:
                attrs["material"] = mat.title()
                break
        return attrs
