"""
API endpoints for DealFinder AI Shopping Assistant and Centralized AI Gateway.
Strictly enforces authentication, real DB plan verification, and capability gating.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from ..auth import get_current_user, get_user_plan_from_db
from ..config import settings
from .cache import ai_cache, generate_cache_key, is_personalized
from .gateway import (
    GatewayQueueFull,
    GatewayQueueTimeout,
    GatewayServiceUnavailable,
    UserInflightExceeded,
    centralized_gateway,
)
from .grounding import (
    build_grounded_messages,
    deterministic_empty_grounding_response,
    retrieve_grounding_candidates,
    validate_and_render_grounded_response,
)
from .health import circuit_registry
from .limiter import PlanRateLimiter, QuotaExceededException, RateLimitExceededException, plan_limiter
from .metrics import ai_metrics
from ..plans import PLAN_CAPABILITIES, require_capability
from .router import classify_route, execute_search_route

logger = logging.getLogger("dealfinder.ai.api")

ai_api_router = APIRouter(prefix="/api/v1/ai", tags=["AI Shopping Assistant"])


class AIAssistantRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000, description="The user's shopping query or comparison request")
    conversation_history: Optional[List[Dict[str, str]]] = Field(default=None, description="Previous conversation turns")
    preferences: Optional[Dict[str, Any]] = Field(default=None, description="User shopping preferences")
    watchlist_context: Optional[List[Any]] = Field(default=None, description="Active user watchlist context")
    # Note: any client-supplied 'plan' or 'tier' field in the body will be strictly ignored.


class AIAssistantResponse(BaseModel):
    route: str
    llm_used: bool
    summary: str
    comparison_notes: Optional[str] = None
    products: List[Dict[str, Any]] = Field(default_factory=list)
    total_matches: int = 0
    cache_hit: bool = False
    provider_used: Optional[str] = None


@ai_api_router.get("/status")
async def get_ai_status(
    user: Dict[str, Any] = Depends(get_current_user),
    plan: str = Depends(get_user_plan_from_db),
) -> Dict[str, Any]:
    """
    Returns AI capability status for the authenticated user.
    Plan is strictly loaded from the database, never trusted from client input.
    """
    capabilities = PLAN_CAPABILITIES.get(plan, {})
    ai_enabled = capabilities.get("ai_assistant", False)
    return {
        "ai_enabled": ai_enabled,
        "plan": plan,
    }


@ai_api_router.post("/assistant", response_model=AIAssistantResponse)
async def ai_shopping_assistant(
    request_data: AIAssistantRequest,
    response: Response,
    user: Dict[str, Any] = Depends(get_current_user),
    plan: str = Depends(get_user_plan_from_db),
    _has_cap: bool = Depends(require_capability("ai_assistant")),
) -> Dict[str, Any]:
    """
    Primary AI Shopping Assistant endpoint.
    Order of operations:
      1. authenticate (get_current_user) -> 401 if unauthenticated.
      2. load real plan from DB (get_user_plan_from_db).
      3. require_capability('ai_assistant') -> 403 feature_locked for FREE users.
      4. rate limit and quota check.
      5. deterministic routing (search vs llm).
      6. grounding against DealFinder catalog.
      7. safe cache check.
      8. gateway execution with bounded queue and multi-provider fallback.
    """
    user_id = user.get("user_id") or user.get("email") or "anonymous"
    raw_query = request_data.query.strip()
    overall_start = time.perf_counter()

    # 1. Classify route
    route = classify_route(raw_query)

    # 2. Search route (0 LLM tokens, 0 plan quota consumed)
    if route == "search":
        search_res = await execute_search_route(raw_query)
        latency_ms = int((time.perf_counter() - overall_start) * 1000)
        await ai_metrics.record_request(
            user_id=user_id,
            plan=plan,
            route="search",
            provider="local_search",
            status="success",
            latency_ms=latency_ms,
            queue_wait_ms=0,
            cache_hit=False,
            fallback_count=0,
        )
        return {
            "route": "search",
            "llm_used": False,
            "summary": search_res["summary"],
            "comparison_notes": None,
            "products": search_res["products"],
            "total_matches": search_res["total_matches"],
            "cache_hit": False,
            "provider_used": "search_engine",
        }

    # 3. LLM route: enforce rate limits and daily quota
    try:
        await plan_limiter.check_and_consume_quota(user_id=user_id, plan=plan)
    except RateLimitExceededException as exc:
        response.headers["Retry-After"] = str(exc.retry_after)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"error": "rate_limit_exceeded", "message": exc.message, "retry_after": exc.retry_after},
        )
    except QuotaExceededException as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"error": "quota_exceeded", "message": exc.message, "reset_at": exc.reset_at},
        )

    # 4. Grounding: retrieve real candidates from DealFinder
    candidates = await retrieve_grounding_candidates(raw_query)
    if not candidates:
        # Zero matching candidates -> deterministic zero-LLM response
        empty_res = deterministic_empty_grounding_response(raw_query)
        latency_ms = int((time.perf_counter() - overall_start) * 1000)
        await ai_metrics.record_request(
            user_id=user_id,
            plan=plan,
            route="llm",
            provider="grounding_guardrail",
            status="success",
            latency_ms=latency_ms,
            queue_wait_ms=0,
            cache_hit=False,
            fallback_count=0,
        )
        return {
            "route": "llm",
            "llm_used": False,
            "summary": empty_res["summary"],
            "comparison_notes": None,
            "products": [],
            "total_matches": 0,
            "cache_hit": False,
            "provider_used": "deterministic_grounding",
        }

    # 5. Check personalization boundary for caching
    personalized = is_personalized(
        conversation_history=request_data.conversation_history,
        user_preferences=request_data.preferences,
        watchlist_context=request_data.watchlist_context,
    )

    cache_key = "" if personalized else generate_cache_key(raw_query, candidates, route="llm")

    async def _execute_provider_call() -> Dict[str, Any]:
        """Inner execution function passed to gateway / single-flight."""
        messages = build_grounded_messages(
            query=raw_query,
            candidates=candidates,
            conversation_history=request_data.conversation_history,
        )
        # Intelligent role detection for optimal model routing
        lower_q = raw_query.lower()
        if any(w in lower_q for w in (" vs ", "compare", "difference between")):
            req_role = "comparison"
        elif any(w in lower_q for w in ("deal", "worth it", "good price", "cheap")):
            req_role = "deal_analysis"
        elif any(w in lower_q for w in ("review", "summary", "pros and cons")):
            req_role = "review_summarization"
        else:
            req_role = "shopping_assistant"

        prov_result, q_wait_ms, fb_count = await centralized_gateway.execute_with_gateway(
            user_id=user_id,
            messages=messages,
            max_tokens=getattr(settings, "ai_max_output_tokens", 800),
            role=req_role,
        )
        rendered = validate_and_render_grounded_response(prov_result.content, candidates)
        rendered["provider_used"] = prov_result.provider
        rendered["model_used"] = prov_result.model
        rendered["queue_wait_ms"] = q_wait_ms
        rendered["fallback_count"] = fb_count
        return rendered

    try:
        if not personalized:
            # Use safe cache with single-flight coalescing
            rendered_data, was_cache_hit = await ai_cache.single_flight_execute(
                cache_key, _execute_provider_call
            )
            # Preserve execution metadata (provider_used, model_used, etc.) across cache/render validation
            meta_info = {
                "provider_used": rendered_data.get("provider_used"),
                "model_used": rendered_data.get("model_used"),
                "queue_wait_ms": rendered_data.get("queue_wait_ms", 0),
                "fallback_count": rendered_data.get("fallback_count", 0),
            }
            # Re-validate candidate prices at render time
            rendered_data = validate_and_render_grounded_response(
                rendered_data.get("summary", ""), candidates
            )
            rendered_data.update(meta_info)
        else:
            # Personalized requests bypass shared cache completely
            rendered_data = await _execute_provider_call()
            was_cache_hit = False

        # Only consume daily plan quota if it was NOT a cache hit!
        if not was_cache_hit:
            await plan_limiter.record_daily_consumption(user_id=user_id)

        latency_ms = int((time.perf_counter() - overall_start) * 1000)
        await ai_metrics.record_request(
            user_id=user_id,
            plan=plan,
            route="llm",
            provider=rendered_data.get("provider_used", "unknown"),
            status="success",
            latency_ms=latency_ms,
            queue_wait_ms=rendered_data.get("queue_wait_ms", 0),
            cache_hit=was_cache_hit,
            fallback_count=rendered_data.get("fallback_count", 0),
        )

        return {
            "route": "llm",
            "llm_used": not was_cache_hit,
            "summary": rendered_data.get("summary", ""),
            "comparison_notes": rendered_data.get("comparison_notes"),
            "products": rendered_data.get("products", []),
            "total_matches": len(rendered_data.get("products", [])),
            "cache_hit": was_cache_hit,
            "provider_used": rendered_data.get("provider_used"),
        }

    except UserInflightExceeded as exc:
        response.headers["Retry-After"] = str(exc.retry_after)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"error": "too_many_requests", "message": str(exc), "retry_after": exc.retry_after},
        )
    except GatewayQueueFull as exc:
        response.headers["Retry-After"] = str(exc.retry_after)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"error": "queue_full", "message": "AI Assistant queue is currently full. Please try again shortly.", "retry_after": exc.retry_after},
        )
    except GatewayQueueTimeout as exc:
        response.headers["Retry-After"] = str(exc.retry_after)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "queue_timeout", "message": "Request timed out waiting for an available AI worker.", "retry_after": exc.retry_after},
        )
    except GatewayServiceUnavailable as exc:
        # Graceful degradation with candidate deals included
        latency_ms = int((time.perf_counter() - overall_start) * 1000)
        await ai_metrics.record_request(
            user_id=user_id,
            plan=plan,
            route="llm",
            provider="none",
            status="failure",
            latency_ms=latency_ms,
            queue_wait_ms=0,
            cache_hit=False,
            fallback_count=0,
            error_class="GatewayServiceUnavailable",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": "ai_unavailable",
                "code": "AI_SERVICE_UNAVAILABLE",
                "message": "AI Shopping Assistant is temporarily unavailable. You can still search products normally.",
                "retryable": True,
                "products": candidates,
            },
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[AIAssistant] Unexpected error: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "internal_error", "message": "An unexpected error occurred."},
        )


# Admin AI Metrics Endpoint
admin_ai_router = APIRouter(prefix="/api/v1/admin", tags=["Admin AI Metrics"])


@admin_ai_router.get("/ai-metrics")
async def get_admin_ai_metrics(
    x_admin_key: Optional[str] = Header(None, alias="X-Admin-Key"),
) -> Dict[str, Any]:
    """
    Returns aggregated metrics and provider circuit status.
    Protected by X-Admin-Key if ADMIN_API_KEY is set in settings.
    """
    if settings.admin_api_key and settings.admin_api_key.strip():
        if not x_admin_key or x_admin_key.strip() != settings.admin_api_key.strip():
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized: valid X-Admin-Key required",
            )

    summary = ai_metrics.get_summary()
    summary["circuit_breakers"] = circuit_registry.get_all_status()
    return summary
