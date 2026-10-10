"""
DealFinder Centralized Plan & Access Control Architecture.
Controls feature access across FREE, PRO, and ULTRA tiers.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional, Union
from fastapi import Depends, HTTPException

logger = logging.getLogger("dealfinder.plans")

# Plan Tier Constants
PLAN_FREE = "free"
PLAN_PRO = "pro"
PLAN_ULTRA = "ultra"
ALL_PLANS = [PLAN_FREE, PLAN_PRO, PLAN_ULTRA]

# Tier-based Tracked Product Price Refresh Intervals (Hours)
# FREE: 24h, PRO: 8h, ULTRA: 3h
TIER_REFRESH_INTERVALS_HOURS: Dict[str, float] = {
    PLAN_FREE: 24.0,
    PLAN_PRO: 8.0,
    PLAN_ULTRA: 3.0,
}


def get_tier_refresh_interval_hours(raw_tier: Optional[str]) -> float:
    """Return refresh interval in hours for a tier (FREE: 24h, PRO: 8h, ULTRA: 3h)."""
    norm = normalize_plan(raw_tier)
    return TIER_REFRESH_INTERVALS_HOURS.get(norm, 24.0)

# Demo Accounts for Testing/Evaluation (Passwordless local bypass)
DEMO_ACCOUNTS: Dict[str, str] = {
    "free@gmail.com": PLAN_FREE,
    "pro@gmail.com": PLAN_PRO,
    "ultra@gmail.com": PLAN_ULTRA,
}

# Central Feature Matrix
# True = Available, False = Locked
PLAN_FEATURES: Dict[str, Dict[str, bool]] = {
    PLAN_FREE: {
        "deal_finder": True,
        "deal_search": True,
        "product_browsing": True,
        "product_details": True,
        "24h_updates": True,
        "30min_updates": False,
        "new_deal_discovery": True,
        "price_updates": True,
        "ai_assistant": False,
        "compare": False,
        "watchlist": False,
    },
    PLAN_PRO: {
        "deal_finder": True,
        "deal_search": True,
        "product_browsing": True,
        "product_details": True,
        "24h_updates": False,
        "30min_updates": True,
        "new_deal_discovery": True,
        "price_updates": True,
        "ai_assistant": True,
        "compare": True,
        "watchlist": True,
    },
    PLAN_ULTRA: {
        "deal_finder": True,
        "deal_search": True,
        "product_browsing": True,
        "product_details": True,
        "24h_updates": False,
        "30min_updates": True,
        "new_deal_discovery": True,
        "price_updates": True,
        "ai_assistant": True,
        "compare": True,
        "watchlist": True,
    },
}

FEATURE_LOCKED_MESSAGES: Dict[str, str] = {
    "ai_assistant": "AI Shopping Assistant is available with Pro and Ultra.",
    "compare": "Compare is available on Pro and Ultra.",
    "watchlist": "Watchlist is available on Pro and Ultra.",
    "30min_updates": "30-minute automated updates are available on Pro and Ultra.",
}


def normalize_plan(raw_plan: Optional[str]) -> str:
    """Normalize and validate plan tier."""
    if not raw_plan:
        return PLAN_FREE
    clean = str(raw_plan).strip().lower()
    return clean if clean in ALL_PLANS else PLAN_FREE


def get_user_plan(user: Optional[Union[dict, str]]) -> str:
    """Extract canonical plan tier from user dict, email, or tier string."""
    if not user:
        return PLAN_FREE
    if isinstance(user, str):
        cleaned = user.strip().lower()
        if cleaned in DEMO_ACCOUNTS:
            return DEMO_ACCOUNTS[cleaned]
        return normalize_plan(cleaned)
    if isinstance(user, dict):
        email = (user.get("email") or "").strip().lower()
        if email in DEMO_ACCOUNTS:
            return DEMO_ACCOUNTS[email]
        return normalize_plan(user.get("plan") or user.get("tier") or PLAN_FREE)
    return PLAN_FREE


def can_access(user: Optional[Union[dict, str]], feature: str) -> bool:
    """
    Central access check: can_access(user, feature).
    Evaluates whether the specified user or plan tier is authorized for the feature.
    """
    plan = get_user_plan(user)
    features_for_plan = PLAN_FEATURES.get(plan, PLAN_FEATURES[PLAN_FREE])
    return bool(features_for_plan.get(feature, False))


def get_feature_locked_detail(feature: str, current_plan: str = PLAN_FREE) -> Dict[str, Any]:
    return {
        "error": "feature_locked",
        "feature": feature,
        "current_plan": current_plan,
        "required_plans": ["pro", "ultra"],
        "message": FEATURE_LOCKED_MESSAGES.get(feature, f"{feature} is available on Pro and Ultra."),
        "upgrade_target": "pro",
    }


def require_feature(feature: str) -> Callable:
    """FastAPI dependency factory for endpoint-level authorization gating."""
    from .auth import get_current_user_or_guest

    def dependency(user: dict = Depends(get_current_user_or_guest)) -> dict:
        if not can_access(user, feature):
            plan = get_user_plan(user)
            logger.info(
                "[FEATURE GATING] Access denied for feature '%s' on plan '%s' (user: %s)",
                feature,
                plan,
                user.get("email", "anonymous"),
            )
            raise HTTPException(
                status_code=403,
                detail=get_feature_locked_detail(feature, plan),
            )
        return user

    return dependency


# ==============================================================================
# Capability-Based Access Control (AI Assistant Architecture - Step 1 & 2)
# ==============================================================================
PLAN_CAPABILITIES: Dict[str, Dict[str, bool]] = PLAN_FEATURES


def require_capability(capability: str) -> Callable:
    """FastAPI dependency requiring an authenticated user with the specified capability.
    Validates strictly against the canonical database user record.
    """
    from .auth import get_current_user, get_user_plan_from_db

    def dependency(user: dict = Depends(get_current_user)) -> dict:
        plan = get_user_plan_from_db(user)
        caps = PLAN_CAPABILITIES.get(plan, PLAN_CAPABILITIES[PLAN_FREE])
        if not caps.get(capability, False):
            try:
                from .ai.metrics import ai_metrics
                ai_metrics.record_rejected_free(user.get("user_id", "anonymous"))
            except Exception:
                pass
            logger.info(
                "[CAPABILITY GATING] Denied capability '%s' on canonical DB plan '%s' (user: %s)",
                capability,
                plan,
                user.get("email", "anonymous"),
            )
            raise HTTPException(
                status_code=403,
                detail=get_feature_locked_detail(capability, plan),
            )
        return user

    return dependency

