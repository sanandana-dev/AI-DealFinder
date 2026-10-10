"""
Engine 1 - ULTRA Spec Verification.

Deterministically verifies a product variant's advertised configuration
against the user's mandatory requirements using `app.requirements`.

Rules:
  * Requirement + known value, value meets minimum  -> PASS (VERIFIED)
  * Requirement + known value, value below minimum  -> VIOLATED + ineligible
  * Requirement + unknown value                     -> UNVERIFIED (never a pass)
  * No requirements                                  -> INSUFFICIENT_DATA
  * Verification reads only the exact product record supplied (variant isolation).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ... import requirements as reqmod

_SPEC_ATTRS = ["storage", "ram", "color", "gpu", "screen_size", "cpu"]


def _product_spec_map(product_row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    spec_map: Dict[str, Any] = {}
    if not product_row:
        return spec_map
    for attr in _SPEC_ATTRS:
        value = product_row.get(attr)
        if value is not None and str(value).strip():
            spec_map[attr] = value
    return spec_map


def _product_text(product_row: Optional[Dict[str, Any]]) -> str:
    if not product_row:
        return ""
    parts = [str(product_row.get("canonical_title") or "")]
    for attr in _SPEC_ATTRS:
        value = product_row.get(attr)
        if value is not None:
            parts.append(str(value))
    return " ".join(parts)


def normalize_user_requirements(
    requirements: Optional[Dict[str, Any]] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    return reqmod.normalize_requirements(requirements, **kwargs)


def verify_configuration(
    product_row: Optional[Dict[str, Any]],
    offer_row: Optional[Dict[str, Any]] = None,
    requirements: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return the structured, data-verified configuration report."""
    spec_map = _product_spec_map(product_row)
    text = _product_text(product_row)
    reqs = reqmod.normalize_requirements(requirements)
    price = None
    if offer_row:
        price = offer_row.get("current_price") or offer_row.get("mrp")

    evaluation = reqmod.evaluate_product_requirements(
        reqs,
        product_specs=spec_map,
        product_text=text,
        price=price,
    )
    payload = evaluation.as_dict()

    verified_fields: List[Dict[str, Any]] = []
    citations: List[Dict[str, Any]] = []
    for field in payload["fields"]:
        if field["status"] == reqmod.STATUS_PASS:
            verified_fields.append(
                {"field": field["field"], "found": field["found"],
                 "required": field["requirement"]}
            )
            citations.append({
                "claim": f"{field['field']} verified",
                "evidence": str(field["found"]),
                "source_attribute": field["field"],
                "status": "VERIFIED",
            })
        elif field["status"] == reqmod.STATUS_VIOLATED:
            citations.append({
                "claim": f"{field['field']} below requirement",
                "evidence": f"required {field['requirement']}, found {field['found']}",
                "source_attribute": field["field"],
                "status": "VIOLATED",
            })

    return {
        "product_id": (product_row or {}).get("product_id"),
        "product_name": (product_row or {}).get("canonical_title"),
        "specifications": spec_map,
        "requirements_used": reqs if reqs else {},
        "requirements_source": "user" if requirements else "none",
        "configuration_verified": payload,
        "verification_status": payload["overall_status"],
        "combination_status": payload["compliance_status"],
        "flags": {
            "eligible": payload["eligible"],
            "ineligible_for_recommendation": payload["ineligible_for_recommendation"],
            "unverified_fields": payload["unverified"],
            "violated_fields": payload["violations"],
            "verified_fields": [f["field"] for f in verified_fields],
        },
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "_citations": citations,
    }


def compare_against_requirement_sets(
    product_row: Optional[Dict[str, Any]],
    requirement_sets: Dict[str, Optional[Dict[str, Any]]],
    offer_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate the same variant against several named requirement sets."""
    out: Dict[str, Any] = {}
    for name, requirements in (requirement_sets or {}).items():
        out[name] = verify_configuration(
            product_row, offer_row=offer_row, requirements=requirements
        )
    return out