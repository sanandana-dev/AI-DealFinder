"""
Base Category Strategy class.
Defines store filtering, category attribute extraction, and ranking behavior.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional

from ...adapters.base import BaseStoreAdapter
from ...models import VariantResult
from ..intent import QueryIntent


class BaseCategoryStrategy(ABC):
    """Abstract base for category-specific search strategies."""

    category_slug: str = "general"
    category_name: str = "General"
    allowed_stores: List[str] = ["amazon", "flipkart"]
    attributes: List[str] = ["brand"]

    def filter_adapters(self, all_adapters: List[BaseStoreAdapter]) -> List[BaseStoreAdapter]:
        """
        Filter the global set of store adapters down to only those applicable
        to this category.
        """
        allowed = {s.lower() for s in self.allowed_stores}
        # Keep deal_feed always if available as a community aggregator
        allowed.add("deal_feed")

        filtered = []
        for adapter in all_adapters:
            sid = adapter.store_id.lower()
            if sid in allowed or any(allowed_store in sid for allowed_store in allowed):
                filtered.append(adapter)

        # Fallback: if all filtered out, return original adapters
        return filtered if filtered else all_adapters

    def extract_attributes(self, query: str) -> Dict[str, Any]:
        """Extract category-specific facets or specs from the query."""
        return {}

    def rank_results(self, results: List[VariantResult], intent: QueryIntent) -> List[VariantResult]:
        """
        Default ranking: prioritizes empirical deal score and verified discount.
        """
        return sorted(
            results,
            key=lambda r: (
                r.best_offer.deal_score if r.best_offer.deal_score is not None else -1.0,
                r.best_offer.offer.verified_discount_pct or 0.0,
            ),
            reverse=True,
        )
