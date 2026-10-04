"""
Centralized AI Model Registry for DealFinder.
Authoritative source for model metadata, capability tags, free/paid classification,
and role-based routing assignments.

Zero OpenAI dependencies. All models verified against current official documentation/APIs (October 2026).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

logger = logging.getLogger("dealfinder.ai.model_registry")


class FreeTierType(str, Enum):
    FREE_API = "FREE_API"                 # Category A: Actually costs $0 for API usage under provider's current free tier
    FREE_WITH_LIMITS = "FREE_WITH_LIMITS" # Category B: $0 under RPM/TPM/daily quota limits
    FREE_TRIAL = "FREE_TRIAL"             # Category C: Temporary credits (expires, e.g. Cerebras $5 trial)
    OPEN_WEIGHT = "OPEN_WEIGHT"           # Category D: Open weights, but hosted API inference requires payment
    PAID = "PAID"                         # Category E: Commercial paid tier / billing required


class SpeedClass(str, Enum):
    ULTRA_FAST = "ultra_fast"  # > 150 tokens/sec (Groq, Flash-Lite)
    FAST = "fast"              # 80-150 tokens/sec (OpenRouter free, 8B/17B models)
    MEDIUM = "medium"          # 30-80 tokens/sec (70B reasoning models)
    SLOW = "slow"              # < 30 tokens/sec


class AIRole(str, Enum):
    GENERAL_ASSISTANT = "general_assistant"
    QUERY_UNDERSTANDING = "query_understanding"
    PRODUCT_COMPARISON = "product_comparison"
    DEAL_ANALYSIS = "deal_analysis"
    REVIEW_SUMMARIZATION = "review_summarization"
    SHOPPING_ASSISTANT = "shopping_assistant"
    FALLBACK = "fallback"


@dataclass
class ModelMetadata:
    provider: str
    model_id: str
    display_name: str
    is_free: bool
    free_tier_type: FreeTierType
    priority: int
    context_window: int
    supports_tools: bool
    supports_json: bool
    supports_vision: bool
    supports_reasoning: bool
    max_output: int
    speed_class: SpeedClass
    status: str = "active"  # "active", "deprecated", "removed"
    rate_limits: Optional[Dict[str, Any]] = None
    recommended_roles: List[AIRole] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "model_id": self.model_id,
            "display_name": self.display_name,
            "is_free": self.is_free,
            "free_tier_type": self.free_tier_type.value,
            "priority": self.priority,
            "context_window": self.context_window,
            "supports_tools": self.supports_tools,
            "supports_json": self.supports_json,
            "supports_vision": self.supports_vision,
            "supports_reasoning": self.supports_reasoning,
            "max_output": self.max_output,
            "speed_class": self.speed_class.value,
            "status": self.status,
            "recommended_roles": [r.value for r in self.recommended_roles],
            "notes": self.notes,
        }


# ==============================================================================
# AUTHORITATIVE MODEL CATALOG (OCTOBER 2026 VERIFIED)
# ==============================================================================

MODEL_CATALOG: List[ModelMetadata] = [
    # --------------------------------------------------------------------------
    # 1. OpenRouter (Official Free Models from live OpenRouter Catalog)
    # --------------------------------------------------------------------------
    ModelMetadata(
        provider="openrouter",
        model_id="openrouter/free",
        display_name="OpenRouter Free Auto-Router",
        is_free=True,
        free_tier_type=FreeTierType.FREE_API,
        priority=1,
        context_window=200000,
        supports_tools=True,
        supports_json=True,
        supports_vision=True,
        supports_reasoning=True,
        max_output=4096,
        speed_class=SpeedClass.FAST,
        status="active",
        recommended_roles=[AIRole.GENERAL_ASSISTANT, AIRole.SHOPPING_ASSISTANT, AIRole.FALLBACK],
        notes="Official OpenRouter free auto-router; dynamically routes to best available free model with zero token costs.",
    ),
    ModelMetadata(
        provider="openrouter",
        model_id="google/gemma-4-31b-it:free",
        display_name="Google Gemma 4 31B Instruct (Free)",
        is_free=True,
        free_tier_type=FreeTierType.FREE_API,
        priority=2,
        context_window=262144,
        supports_tools=True,
        supports_json=True,
        supports_vision=True,
        supports_reasoning=True,
        max_output=8192,
        speed_class=SpeedClass.FAST,
        status="active",
        recommended_roles=[AIRole.SHOPPING_ASSISTANT, AIRole.PRODUCT_COMPARISON],
        notes="High-capacity multimodal free model on OpenRouter with 262k context.",
    ),
    ModelMetadata(
        provider="openrouter",
        model_id="google/gemma-4-26b-a4b-it:free",
        display_name="Google Gemma 4 26B-A4B (Free)",
        is_free=True,
        free_tier_type=FreeTierType.FREE_API,
        priority=2,
        context_window=262144,
        supports_tools=False,
        supports_json=True,
        supports_vision=True,
        supports_reasoning=False,
        max_output=4096,
        speed_class=SpeedClass.FAST,
        status="active",
        recommended_roles=[AIRole.QUERY_UNDERSTANDING],
        notes="Fast instruction-tuned lightweight model on OpenRouter.",
    ),
    ModelMetadata(
        provider="openrouter",
        model_id="qwen/qwen3.8-27b:free",
        display_name="Qwen 3.8 27B (Free)",
        is_free=True,
        free_tier_type=FreeTierType.FREE_API,
        priority=3,
        context_window=262144,
        supports_tools=True,
        supports_json=True,
        supports_vision=True,
        supports_reasoning=True,
        max_output=4096,
        speed_class=SpeedClass.FAST,
        status="active",
        recommended_roles=[AIRole.PRODUCT_COMPARISON, AIRole.DEAL_ANALYSIS],
        notes="Excellent structured JSON and multi-aspect comparison capabilities.",
    ),
    ModelMetadata(
        provider="openrouter",
        model_id="nvidia/nemotron-3.5-lightning:free",
        display_name="NVIDIA Nemotron 3.5 Lightning (Free)",
        is_free=True,
        free_tier_type=FreeTierType.FREE_API,
        priority=2,
        context_window=1000000,
        supports_tools=False,
        supports_json=True,
        supports_vision=False,
        supports_reasoning=True,
        max_output=4096,
        speed_class=SpeedClass.FAST,
        status="active",
        recommended_roles=[AIRole.REVIEW_SUMMARIZATION],
        notes="1 Million token context window model on OpenRouter; optimal for summarizing hundreds of product reviews.",
    ),
    ModelMetadata(
        provider="openrouter",
        model_id="nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        display_name="NVIDIA Nemotron 3 Nano Omni Reasoning (Free)",
        is_free=True,
        free_tier_type=FreeTierType.FREE_API,
        priority=3,
        context_window=256000,
        supports_tools=True,
        supports_json=True,
        supports_vision=True,
        supports_reasoning=True,
        max_output=8192,
        speed_class=SpeedClass.FAST,
        status="active",
        recommended_roles=[AIRole.DEAL_ANALYSIS],
        notes="Dedicated reasoning and chain-of-thought analysis for complex price trade-offs.",
    ),

    # --------------------------------------------------------------------------
    # 2. Groq (Ultra-Fast Inference Engine)
    # --------------------------------------------------------------------------
    ModelMetadata(
        provider="groq",
        model_id="meta-llama/llama-4-scout-17b-16e-instruct",
        display_name="Llama 4 Scout 17B Instruct (Groq)",
        is_free=True,
        free_tier_type=FreeTierType.FREE_WITH_LIMITS,
        priority=1,
        context_window=131072,
        supports_tools=True,
        supports_json=True,
        supports_vision=False,
        supports_reasoning=True,
        max_output=4096,
        speed_class=SpeedClass.ULTRA_FAST,
        status="active",
        rate_limits={"rpm": 30, "tpm": 30000, "rpd": 14400},
        recommended_roles=[AIRole.QUERY_UNDERSTANDING, AIRole.SHOPPING_ASSISTANT],
        notes="Groq's production ultra-fast model (>250 tps) with native JSON schema output.",
    ),
    ModelMetadata(
        provider="groq",
        model_id="qwen/qwen3.6-27b",
        display_name="Qwen 3.6 27B (Groq)",
        is_free=True,
        free_tier_type=FreeTierType.FREE_WITH_LIMITS,
        priority=2,
        context_window=131072,
        supports_tools=True,
        supports_json=True,
        supports_vision=False,
        supports_reasoning=True,
        max_output=4096,
        speed_class=SpeedClass.ULTRA_FAST,
        status="active",
        rate_limits={"rpm": 30, "tpm": 30000, "rpd": 14400},
        recommended_roles=[AIRole.PRODUCT_COMPARISON, AIRole.QUERY_UNDERSTANDING],
        notes="High-speed structured output extraction and comparison.",
    ),
    # Groq Deprecated Models Recorded for Audit Traceability:
    ModelMetadata(
        provider="groq",
        model_id="llama-3.1-8b-instant",
        display_name="Llama 3.1 8B Instant (Deprecated on Groq)",
        is_free=False,
        free_tier_type=FreeTierType.PAID,
        priority=99,
        context_window=131072,
        supports_tools=False,
        supports_json=True,
        supports_vision=False,
        supports_reasoning=False,
        max_output=4096,
        speed_class=SpeedClass.ULTRA_FAST,
        status="deprecated",
        notes="Deprecated on Groq Free tier August 2026; replaced by meta-llama/llama-4-scout-17b-16e-instruct.",
    ),
    ModelMetadata(
        provider="groq",
        model_id="llama-3.3-70b-versatile",
        display_name="Llama 3.3 70B Versatile (Enterprise on Groq)",
        is_free=False,
        free_tier_type=FreeTierType.PAID,
        priority=99,
        context_window=131072,
        supports_tools=True,
        supports_json=True,
        supports_vision=False,
        supports_reasoning=True,
        max_output=4096,
        speed_class=SpeedClass.ULTRA_FAST,
        status="deprecated",
        notes="Retired from Groq Free tier August 2026; now restricted to committed enterprise accounts.",
    ),

    # --------------------------------------------------------------------------
    # 3. Google Gemini (Google AI Studio Free Tier & Long Context)
    # --------------------------------------------------------------------------
    ModelMetadata(
        provider="gemini",
        model_id="gemini-2.5-flash",
        display_name="Gemini 2.5 Flash",
        is_free=True,
        free_tier_type=FreeTierType.FREE_WITH_LIMITS,
        priority=1,
        context_window=1048576,
        supports_tools=True,
        supports_json=True,
        supports_vision=True,
        supports_reasoning=True,
        max_output=8192,
        speed_class=SpeedClass.FAST,
        status="active",
        rate_limits={"rpm": 15, "tpm": 250000, "rpd": 1000},
        recommended_roles=[AIRole.SHOPPING_ASSISTANT, AIRole.REVIEW_SUMMARIZATION, AIRole.GENERAL_ASSISTANT],
        notes="Google's active production workhorse with 1M context, multimodal input, and native free tier.",
    ),
    ModelMetadata(
        provider="gemini",
        model_id="gemini-1.5-flash",
        display_name="Gemini 1.5 Flash (Fallback)",
        is_free=True,
        free_tier_type=FreeTierType.FREE_WITH_LIMITS,
        priority=2,
        context_window=1048576,
        supports_tools=True,
        supports_json=True,
        supports_vision=True,
        supports_reasoning=False,
        max_output=8192,
        speed_class=SpeedClass.FAST,
        status="active",
        rate_limits={"rpm": 15, "tpm": 250000, "rpd": 1000},
        recommended_roles=[AIRole.FALLBACK, AIRole.QUERY_UNDERSTANDING],
        notes="High-availability fallback model with established rate limits.",
    ),
    ModelMetadata(
        provider="gemini",
        model_id="gemini-3.5-flash-lite",
        display_name="Gemini 3.5 Flash-Lite",
        is_free=True,
        free_tier_type=FreeTierType.FREE_WITH_LIMITS,
        priority=3,
        context_window=1048576,
        supports_tools=True,
        supports_json=True,
        supports_vision=True,
        supports_reasoning=False,
        max_output=4096,
        speed_class=SpeedClass.ULTRA_FAST,
        status="active",
        rate_limits={"rpm": 15, "tpm": 250000, "rpd": 1000},
        recommended_roles=[AIRole.QUERY_UNDERSTANDING],
        notes="High-throughput, lowest-latency model for JSON schema extraction.",
    ),

    # --------------------------------------------------------------------------
    # 4. NVIDIA NIM (Hosted Free Endpoints on integrate.api.nvidia.com)
    # --------------------------------------------------------------------------
    ModelMetadata(
        provider="nvidia",
        model_id="meta/llama-3.3-70b-instruct",
        display_name="NVIDIA NIM Llama 3.3 70B Instruct",
        is_free=True,
        free_tier_type=FreeTierType.FREE_WITH_LIMITS,
        priority=1,
        context_window=131072,
        supports_tools=True,
        supports_json=True,
        supports_vision=False,
        supports_reasoning=True,
        max_output=4096,
        speed_class=SpeedClass.MEDIUM,
        status="active",
        rate_limits={"rpm": 40, "tpm": 40000},
        recommended_roles=[AIRole.PRODUCT_COMPARISON, AIRole.DEAL_ANALYSIS, AIRole.SHOPPING_ASSISTANT],
        notes="Primary reasoning engine hosted on NVIDIA NIM; excels at complex price analysis and trade-offs.",
    ),
    ModelMetadata(
        provider="nvidia",
        model_id="meta/llama-3.1-8b-instruct",
        display_name="NVIDIA NIM Llama 3.1 8B Instruct",
        is_free=True,
        free_tier_type=FreeTierType.FREE_WITH_LIMITS,
        priority=2,
        context_window=131072,
        supports_tools=True,
        supports_json=True,
        supports_vision=False,
        supports_reasoning=False,
        max_output=4096,
        speed_class=SpeedClass.FAST,
        status="active",
        rate_limits={"rpm": 40, "tpm": 40000},
        recommended_roles=[AIRole.QUERY_UNDERSTANDING, AIRole.FALLBACK],
        notes="Fast structured parsing model hosted on NVIDIA NIM.",
    ),
    ModelMetadata(
        provider="nvidia",
        model_id="nvidia/llama-3.1-nemotron-70b-instruct",
        display_name="NVIDIA Llama 3.1 Nemotron 70B",
        is_free=True,
        free_tier_type=FreeTierType.FREE_WITH_LIMITS,
        priority=3,
        context_window=131072,
        supports_tools=True,
        supports_json=True,
        supports_vision=False,
        supports_reasoning=True,
        max_output=4096,
        speed_class=SpeedClass.MEDIUM,
        status="active",
        recommended_roles=[AIRole.DEAL_ANALYSIS],
        notes="Fine-tuned for synthetic reasoning and grounded comparisons.",
    ),

    # --------------------------------------------------------------------------
    # 5. OpenCode (Custom / Self-Hosted Adapter)
    # --------------------------------------------------------------------------
    ModelMetadata(
        provider="opencode",
        model_id="opencode-default",
        display_name="OpenCode Default Adapter",
        is_free=True,
        free_tier_type=FreeTierType.OPEN_WEIGHT,
        priority=4,
        context_window=65536,
        supports_tools=False,
        supports_json=True,
        supports_vision=False,
        supports_reasoning=True,
        max_output=4096,
        speed_class=SpeedClass.FAST,
        status="active",
        recommended_roles=[AIRole.FALLBACK],
        notes="Configurable OpenAI-compatible adapter for local or private compute clusters.",
    ),
    ModelMetadata(
        provider="opencode",
        model_id="opencode-fallback",
        display_name="OpenCode Fallback Adapter",
        is_free=True,
        free_tier_type=FreeTierType.OPEN_WEIGHT,
        priority=5,
        context_window=32768,
        supports_tools=False,
        supports_json=True,
        supports_vision=False,
        supports_reasoning=False,
        max_output=2048,
        speed_class=SpeedClass.FAST,
        status="active",
        recommended_roles=[AIRole.FALLBACK],
        notes="Secondary local fallback model.",
    ),

    # --------------------------------------------------------------------------
    # REMOVED / AUDITED PROVIDERS
    # --------------------------------------------------------------------------
    ModelMetadata(
        provider="openai",
        model_id="gpt-4o-mini",
        display_name="OpenAI GPT-4o Mini (REMOVED)",
        is_free=False,
        free_tier_type=FreeTierType.PAID,
        priority=999,
        context_window=128000,
        supports_tools=True,
        supports_json=True,
        supports_vision=True,
        supports_reasoning=True,
        max_output=4096,
        speed_class=SpeedClass.FAST,
        status="removed",
        notes="Completely removed from DealFinder architecture per zero-OpenAI requirement.",
    ),
    ModelMetadata(
        provider="cerebras",
        model_id="llama3.1-8b",
        display_name="Cerebras Llama 3.1 8B (Trial Only)",
        is_free=False,
        free_tier_type=FreeTierType.FREE_TRIAL,
        priority=999,
        context_window=8192,
        supports_tools=False,
        supports_json=True,
        supports_vision=False,
        supports_reasoning=False,
        max_output=4096,
        speed_class=SpeedClass.ULTRA_FAST,
        status="deprecated",
        notes="Cerebras does not provide a permanently free tier (only an expiring 30-day $5 trial requiring credit card). Not activated for zero-budget production.",
    ),
]


# ==============================================================================
# MODEL REGISTRY MANAGER
# ==============================================================================

class ModelRegistry:
    """Authoritative service for model discovery, role routing, and capability queries."""

    def __init__(self, catalog: Optional[List[ModelMetadata]] = None) -> None:
        self._catalog = catalog or MODEL_CATALOG

    def get_all_models(self) -> List[ModelMetadata]:
        return [m for m in self._catalog if m.status == "active"]

    def get_model(self, provider: str, model_id: str) -> Optional[ModelMetadata]:
        prov_norm = provider.strip().lower()
        mid_norm = model_id.strip().lower()
        for m in self._catalog:
            if m.provider.lower() == prov_norm and m.model_id.lower() == mid_norm:
                return m
        return None

    def get_models_for_provider(self, provider: str, active_only: bool = True) -> List[ModelMetadata]:
        prov_norm = provider.strip().lower()
        out = []
        for m in self._catalog:
            if m.provider.lower() == prov_norm:
                if active_only and m.status != "active":
                    continue
                out.append(m)
        return out

    def get_active_free_models(self) -> List[ModelMetadata]:
        return [m for m in self._catalog if m.status == "active" and m.is_free]

    def get_models_for_role(self, role: AIRole, free_only: bool = True) -> List[ModelMetadata]:
        candidates = []
        for m in self._catalog:
            if m.status != "active":
                continue
            if free_only and not m.is_free:
                continue
            if role in m.recommended_roles:
                candidates.append(m)
        return sorted(candidates, key=lambda x: x.priority)

    def get_primary_model_for_role(self, role: AIRole, free_only: bool = True) -> ModelMetadata:
        matches = self.get_models_for_role(role, free_only=free_only)
        if matches:
            return matches[0]
        # Default safety fallback: OpenRouter Free
        return self.get_model("openrouter", "openrouter/free") or self._catalog[0]

    def get_primary_model(self, role: AIRole, free_only: bool = True) -> ModelMetadata:
        """Convenience alias for get_primary_model_for_role."""
        return self.get_primary_model_for_role(role, free_only=free_only)

    def get_fallback_chain_for_role(self, role: AIRole, free_only: bool = True) -> List[ModelMetadata]:
        """Returns ordered list of fallback models across diverse providers for this role."""
        models = self.get_models_for_role(role, free_only=free_only)
        # Ensure provider diversity in fallback chain
        seen_providers = set()
        diverse_chain: List[ModelMetadata] = []
        for m in models:
            if m.provider not in seen_providers:
                diverse_chain.append(m)
                seen_providers.add(m.provider)

        # Always append openrouter/free if not already present
        fallback_default = self.get_model("openrouter", "openrouter/free")
        if fallback_default and fallback_default not in diverse_chain:
            diverse_chain.append(fallback_default)

        return diverse_chain

    def is_model_active(self, provider: str, model_id: str) -> bool:
        m = self.get_model(provider, model_id)
        return bool(m and m.status == "active")

    def validate_model_id(self, provider: str, model_id: str) -> bool:
        return self.is_model_active(provider, model_id)


# Global singleton
model_registry = ModelRegistry()

__all__ = [
    "FreeTierType",
    "SpeedClass",
    "AIRole",
    "ModelMetadata",
    "MODEL_CATALOG",
    "ModelRegistry",
    "model_registry",
]
