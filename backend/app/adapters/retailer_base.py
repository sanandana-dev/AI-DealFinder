"""
Base retailer adapter interface and shared contracts.

Provides standardized price fetching, response validation, and data normalization
for individual retailer adapters (Amazon, Flipkart, Croma, etc.).
"""
from __future__ import annotations

import abc
import logging
from typing import Any, Dict, Optional

from app.models import PriceObservation, VerificationStatus

logger = logging.getLogger("dealfinder.adapters.retailer_base")


class BaseRetailerAdapter(abc.ABC):
    """Abstract base class for all retailer-specific price adapters."""

    def __init__(self, retailer_name: str, base_url: str):
        self.retailer_name = retailer_name
        self.base_url = base_url

    @abc.abstractmethod
    async def fetch_price(
        self, product_id: str, retailer_url: str
    ) -> Optional[PriceObservation]:
        """Fetch current price and availability for a product from this retailer.
        
        Must return a validated PriceObservation or None if unextractable.
        """
        pass

    def validate_response(self, payload: Dict[str, Any]) -> bool:
        """Validate whether an extracted payload contains required fields and sane values."""
        if not isinstance(payload, dict):
            return False
        price = payload.get("price")
        if price is None:
            return False
        try:
            val = float(price)
            if val <= 0:
                return False
        except (ValueError, TypeError):
            return False
        return True

    def build_observation(
        self,
        product_id: str,
        price: float,
        in_stock: bool = True,
        source_type: str = "LIVE_SCRAPE",
        verification_status: str = "LIVE_VERIFIED",
    ) -> PriceObservation:
        """Helper to build a standardized PriceObservation."""
        return PriceObservation(
            product_id=product_id,
            retailer_name=self.retailer_name,
            price=price,
            currency="INR",
            in_stock=in_stock,
            source_type=source_type,
            verification_status=verification_status,
        )

