"""
Automotive Category Strategy.
Targets Amazon, Flipkart, Snapdeal.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .base import BaseCategoryStrategy


class AutomotiveStrategy(BaseCategoryStrategy):
    category_slug: str = "automotive"
    category_name: str = "Automotive"
    allowed_stores: List[str] = ["amazon", "flipkart", "snapdeal"]
    attributes: List[str] = ["vehicle_type", "compatibility", "brand"]

    def extract_attributes(self, query: str) -> Dict[str, Any]:
        lowered = query.lower()
        attrs: Dict[str, Any] = {}

        if re.search(r"\b(car|suv|sedan)\b", lowered):
            attrs["vehicle_type"] = "Car"
        elif re.search(r"\b(bike|motorcycle|scooter|two wheeler)\b", lowered):
            attrs["vehicle_type"] = "Two-Wheeler"

        return attrs
