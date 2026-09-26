"""
DealFinder AI Gateway and Multi-Provider Router package.
"""
from .base import (
    AIErrorCategory,
    AIProviderException,
    AIProviderResponse,
    BaseAIProvider,
    classify_http_status,
    is_retryable_category,
)
from .gateway import AIGateway, GatewayResult, ai_gateway, repair_and_parse_json
from .health_manager import ProviderHealthManager, ProviderStatus, provider_health_manager
from .provider_manager import ProviderManager, provider_manager
from .router import AIRouter, ai_router

__all__ = [
    "AIRouter",
    "ai_router",
    "AIGateway",
    "ai_gateway",
    "GatewayResult",
    "repair_and_parse_json",
    "ProviderManager",
    "provider_manager",
    "ProviderHealthManager",
    "provider_health_manager",
    "ProviderStatus",
    "AIErrorCategory",
    "AIProviderException",
    "AIProviderResponse",
    "BaseAIProvider",
    "classify_http_status",
    "is_retryable_category",
]
