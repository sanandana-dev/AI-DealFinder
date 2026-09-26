"""
Mock AI Provider implementation for offline execution, fallback tier, and deterministic unit tests.
Strictly prohibited from serving production requests when AI_TEST_MODE=false.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional

from ...config import settings
from ..base import (
    AIErrorCategory,
    AIProviderException,
    AIProviderResponse,
    BaseAIProvider,
)

logger = logging.getLogger("dealfinder.ai.mock")


class MockAIProvider(BaseAIProvider):
    """
    High-fidelity mock provider.
    Evaluates structured product inputs and synthesizes authentic analysis JSON.
    Can be dynamically rigged during automated tests to simulate specific status codes or delays.
    Strictly restricted when AI_TEST_MODE=false.
    """

    def __init__(
        self,
        model_name: str = "dealfinder-mock-v1",
        api_key: str = "mock-key",
        timeout_seconds: float = 5.0,
        simulated_status_code: Optional[int] = None,
        simulated_delay_seconds: float = 0.0,
        simulated_invalid_json: bool = False,
        force_enabled: bool = False,
    ) -> None:
        super().__init__("mock", model_name, api_key, timeout_seconds)
        self.simulated_status_code = simulated_status_code
        self.simulated_delay_seconds = simulated_delay_seconds
        self.simulated_invalid_json = simulated_invalid_json
        self.force_enabled = force_enabled

    def is_configured(self) -> bool:
        # Mock provider is only available when explicitly in test mode or force enabled for a unit test
        test_mode = getattr(settings, "ai_test_mode", False)
        return bool(self.force_enabled or test_mode)

    async def generate(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = "json",
    ) -> AIProviderResponse:
        start_time = time.perf_counter()

        if not self.is_configured():
            raise AIProviderException(
                "Mock AI provider is strictly disabled when AI_TEST_MODE=false.",
                category=AIErrorCategory.PERMISSION_ERROR,
                status_code=403,
                provider=self.provider_name,
                model=self.model_name,
                retryable=False,
            )

        if self.simulated_delay_seconds > 0:
            await asyncio.sleep(self.simulated_delay_seconds)

        # Simulate specific failure mode if rigged for testing
        if self.simulated_status_code is not None and self.simulated_status_code != 200:
            if self.simulated_status_code == 401:
                raise AIProviderException("Mock Auth Failure", AIErrorCategory.AUTH_ERROR, 401, self.provider_name, self.model_name, retryable=False)
            elif self.simulated_status_code == 403:
                raise AIProviderException("Mock Permission Denied", AIErrorCategory.PERMISSION_ERROR, 403, self.provider_name, self.model_name, retryable=False)
            elif self.simulated_status_code == 404:
                raise AIProviderException("Mock Model Not Found", AIErrorCategory.NOT_FOUND, 404, self.provider_name, self.model_name, retryable=False)
            elif self.simulated_status_code == 408:
                raise AIProviderException("Mock Timeout", AIErrorCategory.TIMEOUT, 408, self.provider_name, self.model_name, retryable=True)
            elif self.simulated_status_code == 429:
                raise AIProviderException("Mock Rate Limit Exceeded", AIErrorCategory.RATE_LIMIT, 429, self.provider_name, self.model_name, retryable=False)
            elif self.simulated_status_code == 500:
                raise AIProviderException("Mock Internal Server Error", AIErrorCategory.SERVER_ERROR, 500, self.provider_name, self.model_name, retryable=True)
            elif self.simulated_status_code in (502, 503, 504):
                raise AIProviderException("Mock Provider Unavailable", AIErrorCategory.UNAVAILABLE, self.simulated_status_code, self.provider_name, self.model_name, retryable=True)

        if self.simulated_invalid_json:
            return AIProviderResponse(
                content="This is malformed non-JSON plain text with { broken braces and unquoted strings",
                provider_name=self.provider_name,
                model_name=self.model_name,
                latency_ms=10,
                raw_response={"mock": True},
            )

        # Extract product context from messages to produce accurate synthetic analysis
        user_text = ""
        for m in messages:
            if m.get("role") == "user":
                user_text += m.get("content", "") + " "

        # Attempt to discover products in user prompt JSON
        products = []
        try:
            json_match = re.search(r"(\{.*\"products\"\s*:\s*\[.*\]\s*\})", user_text, re.DOTALL)
            if json_match:
                parsed_prompt = json.loads(json_match.group(1))
                products = parsed_prompt.get("products", [])
        except Exception:
            pass

        best_match_title = products[0].get("name", "Top Matching Deal") if products else "No direct catalog match"
        best_price = products[0].get("price", 0) if products else 0
        best_store = products[0].get("store", "Verified Retailer") if products else ""

        warnings = []
        if not products:
            warnings.append("No active store listings satisfied all search filters.")
        else:
            for p in products:
                if p.get("availability") == "out_of_stock":
                    warnings.append(f"{p.get('name', 'Product')} is currently out of stock at {p.get('store', 'store')}.")

        result = {
            "summary": f"Analyzed {len(products)} live deals across stores. Best deal found at {best_store} for ₹{best_price:,.0f}." if products else "No matching products were found in current retailer scans.",
            "best_match": best_match_title,
            "products": [
                {
                    "name": p.get("name", "Product"),
                    "price": p.get("price", 0),
                    "store": p.get("store", "Store"),
                    "verdict": "BUY NOW" if p.get("price", 0) <= best_price else "CONSIDER",
                    "pros": ["Verified genuine discount", "In-stock retailer offer"],
                    "cons": ["Limited stock available"],
                }
                for p in products[:5]
            ],
            "alternatives": [
                {
                    "name": p.get("name", "Alternative"),
                    "price": p.get("price", 0),
                    "store": p.get("store", "Store"),
                    "tradeoff": "Slightly higher price or different configuration",
                }
                for p in products[5:8]
            ],
            "warnings": warnings,
            "buy_now": [p.get("name") for p in products[:2] if p.get("name")],
            "wait": [p.get("name") for p in products[2:4] if p.get("name")],
            "reasoning": f"Cross-referenced historical discounts across stores. {best_match_title} offers the highest empirical value within user budget constraints.",
        }

        latency_ms = int((time.perf_counter() - start_time) * 1000)
        return AIProviderResponse(
            content=json.dumps(result),
            provider_name=self.provider_name,
            model_name=self.model_name,
            latency_ms=latency_ms,
            raw_response={"mock": True, "items_analyzed": len(products)},
        )
