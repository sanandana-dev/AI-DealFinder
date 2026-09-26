"""
Gateway facade for backward compatibility with existing DealFinder callers and tests.
Delegates to AIRouter while preserving the original AIGateway API contract.
"""
from __future__ import annotations

from typing import List, Optional

from .base import BaseAIProvider
from .health_manager import provider_health_manager
from .router import AIRouter, GatewayResult, repair_and_parse_json


class AIGateway(AIRouter):
    """
    Backward-compatible AIGateway facade that inherits full multi-provider and
    health tracking capabilities from AIRouter.
    """

    def __init__(
        self,
        providers: Optional[List[BaseAIProvider]] = None,
        max_retries: Optional[int] = None,
        backoff_base_seconds: float = 0.3,
    ) -> None:
        super().__init__(
            providers=providers,
            max_retries=max_retries,
            backoff_base_seconds=backoff_base_seconds,
            health_manager=provider_health_manager,
        )


# Global gateway singleton (aliases the master router instance)
ai_gateway = AIGateway()

__all__ = [
    "AIGateway",
    "GatewayResult",
    "ai_gateway",
    "repair_and_parse_json",
]
