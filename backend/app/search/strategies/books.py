"""
Books & Stationery Category Strategy.
Targets Amazon, Flipkart, Snapdeal.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .base import BaseCategoryStrategy


class BooksStationeryStrategy(BaseCategoryStrategy):
    category_slug: str = "books-stationery"
    category_name: str = "Books & Stationery"
    allowed_stores: List[str] = ["amazon", "flipkart", "snapdeal"]
    attributes: List[str] = ["author", "format", "edition", "language", "isbn"]

    def extract_attributes(self, query: str) -> Dict[str, Any]:
        lowered = query.lower()
        attrs: Dict[str, Any] = {}

        for fmt in ["hardcover", "paperback", "kindle", "audiobook"]:
            if fmt in lowered:
                attrs["format"] = fmt.title()
                break

        # ISBN
        m_isbn = re.search(r"\b(?:isbn[- ]*1[03]?:? )?(?=[0-9X]{10}$|(?=(?:[0-9]+[- ]){3})[- 0-9X]{13}$|97[89][0-9]{10}$|(?=(?:[0-9]+[- ]){4})[- 0-9]{17}$)(?:97[89][- ]?)?[0-9]{1,5}[- ]?[0-9]+[- ]?[0-9]+[- ]?[0-9X]\b", query)
        if m_isbn:
            attrs["isbn"] = m_isbn.group(0).replace("-", "").replace(" ", "")

        return attrs
