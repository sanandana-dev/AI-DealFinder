"""
ULTRA Buyer Intelligence API router.

Every endpoint is dependency-gated on an authenticated ULTRA plan
(server-side verifed). Unauthenticated -> 401, non-ULTRA -> 403 with the
ultra/forbidden payload.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from . import service as ultra_service
from . import store
from .gating import require_ultra

router = APIRouter(prefix="/api/ultra", tags=["ultra-buyer-intelligence"])


class CartItemInput(BaseModel):
    product_id: str
    source_product_id: Optional[str] = None
    offer_id: Optional[str] = None
    quantity: int = 1
    score: Optional[float] = None
    listed_price: Optional[float] = None
    min_spec_requirements: Dict[str, Any] = Field(default_factory=dict)


class CartOptimizeRequest(BaseModel):
    target_budget: Optional[float] = None
    strategy: str = "balanced"
    items: List[CartItemInput] = Field(default_factory=list)


class ProfileUpdateRequest(BaseModel):
    preferred_categories: Optional[List[str]] = None
    preferred_brands: Optional[List[str]] = None
    rejected_brands: Optional[List[str]] = None
    budget_sensitivity: Optional[str] = None
    performance_priority: Optional[str] = None
    explicit_spec_preferences: Optional[Dict[str, Any]] = None


class ProfileToggleRequest(BaseModel):
    enabled: bool


@router.get("/intelligence/product/{product_id}")
def product_intelligence(
    product_id: str,
    offer_id: Optional[str] = Query(default=None),
    requirements_raw: Optional[str] = Query(default=None, alias="requirements"),
    user: Dict[str, Any] = Depends(require_ultra),
):
    """Full per-product Buyer Intelligence report for an ULTRA buyer."""
    requirements = None
    if requirements_raw:
        try:
            requirements = json.loads(requirements_raw)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail="requirements must be a valid JSON object",
            ) from exc
        if not isinstance(requirements, dict):
            raise HTTPException(
                status_code=400, detail="requirements must be a JSON object"
            )

    profile = store.get_profile(user["user_id"])
    return ultra_service.build_product_intelligence(
        product_id,
        offer_ref=offer_id,
        requirements=requirements,
        profile=profile,
    )


@router.post("/cart/optimize")
def cart_optimize(
    req: CartOptimizeRequest,
    user: Dict[str, Any] = Depends(require_ultra),
):
    """Optimize an ULTRA buyer's bundle against a verified-cost budget."""
    if not req.items:
        raise HTTPException(status_code=400, detail="items must not be empty")
    items = [
        {
            "product_id": it.product_id,
            "source_product_id": it.source_product_id,
            "offer_id": it.offer_id,
            "quantity": it.quantity,
            "score": it.score,
            "listed_price": it.listed_price,
            "min_spec_requirements": it.min_spec_requirements,
        }
        for it in req.items
    ]
    return ultra_service.build_cart_optimization(
        user["user_id"],
        items,
        target_budget=req.target_budget,
        strategy=req.strategy,
    )


@router.get("/profile")
def get_profile(user: Dict[str, Any] = Depends(require_ultra)):
    """Fetch the ULTRA buyer's personal profile."""
    profile = store.get_or_create_profile(user["user_id"])
    return ultra_service.profile_payload(profile)


@router.put("/profile")
def update_profile(
    req: ProfileUpdateRequest,
    user: Dict[str, Any] = Depends(require_ultra),
):
    """Update the ULTRA buyer's personal profile."""
    updates = req.model_dump(exclude_none=True)
    sensitivity = updates.get("budget_sensitivity")
    if sensitivity is not None and sensitivity.lower() not in ("low", "medium", "high"):
        raise HTTPException(
            status_code=400,
            detail="budget_sensitivity must be one of: low, medium, high",
        )
    profile = store.update_profile(user["user_id"], updates)
    return {
        "status": "success",
        "updated": list(updates.keys()),
        "profile": ultra_service.profile_payload(profile),
    }


@router.post("/profile/reset")
def reset_profile(user: Dict[str, Any] = Depends(require_ultra)):
    """Reset the ULTRA buyer's profile to factory defaults."""
    profile = store.reset_profile(user["user_id"])
    return {
        "status": "success",
        "profile": ultra_service.profile_payload(profile),
    }


@router.patch("/profile/toggle")
def toggle_profile(
    req: ProfileToggleRequest,
    user: Dict[str, Any] = Depends(require_ultra),
):
    """Enable or disable personalization for an ULTRA buyer."""
    profile = store.toggle_profile(user["user_id"], req.enabled)
    return {
        "status": "success",
        "personalization_enabled": bool(
            profile.get("personalization_enabled", False)
        ),
        "profile": ultra_service.profile_payload(profile),
    }