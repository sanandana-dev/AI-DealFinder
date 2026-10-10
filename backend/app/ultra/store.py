"""
Persistence layer for the ULTRA Buyer Intelligence Engine.

Every operation is serialized under the same module-level lock as the rest of
the app's SQLite writes (`app.db._lock`) and uses `app.db.get_conn()` so all
ULTRA data shares the production database file.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from .. import db

_PROFILE_COLUMNS = [
    "preferred_categories", "preferred_brands", "rejected_brands",
    "budget_sensitivity", "performance_priority", "explicit_spec_preferences",
    "personalization_enabled", "created_at", "updated_at",
]


def _json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _row_dict(row) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    return dict(row)


# ---------------------------------------------------------------------------
# Product / offer resolution (shared helpers)
# ---------------------------------------------------------------------------
def resolve_product(ref: str) -> Optional[Dict[str, Any]]:
    """Resolve a product by `product_id` (sha256) or `variant_key`."""
    if not ref:
        return None
    with db._lock:
        conn = db.get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM products WHERE product_id = ? OR variant_key = ?",
                (ref, ref),
            ).fetchone()
            return _row_dict(row)
        finally:
            conn.close()


def list_offers_for_product(product_id: str) -> List[Dict[str, Any]]:
    with db._lock:
        conn = db.get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM offers WHERE product_id = ? ORDER BY current_price ASC",
                (product_id,),
            ).fetchall()
            return [_row_dict(r) for r in rows]
        finally:
            conn.close()


def list_catalog_products(limit: int = 500) -> List[Dict[str, Any]]:
    with db._lock:
        conn = db.get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM products ORDER BY last_seen_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [_row_dict(r) for r in rows]
        finally:
            conn.close()


def best_offer_for_product(product_id: str) -> Optional[Dict[str, Any]]:
    """Cheapest available offer for a product."""
    offers = list_offers_for_product(product_id)
    if not offers:
        return None
    return min(offers, key=lambda o: (o.get("current_price") if o.get("current_price") is not None else float("inf")))


def resolve_offer(ref: Optional[str], product_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Resolve an offer by `offer_id`, falling back to the product's cheapest."""
    if ref:
        with db._lock:
            conn = db.get_conn()
            try:
                row = conn.execute(
                    "SELECT * FROM offers WHERE offer_id = ?", (ref,)
                ).fetchone()
                if row:
                    return _row_dict(row)
            finally:
                conn.close()
    if product_id:
        return best_offer_for_product(product_id)
    return None


# ---------------------------------------------------------------------------
# Engine 6: Personal Buyer Profile
# ---------------------------------------------------------------------------
_DEFAULT_PROFILE = {
    "preferred_categories": [],
    "preferred_brands": [],
    "rejected_brands": [],
    "budget_sensitivity": "medium",
    "performance_priority": "balanced",
    "explicit_spec_preferences": {},
    "personalization_enabled": True,
}


def get_profile(user_id: str) -> Optional[Dict[str, Any]]:
    with db._lock:
        conn = db.get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM ultra_buyer_profiles WHERE user_id = ?", (user_id,)
            ).fetchone()
            if row is None:
                return None
            profile = dict(row)
            profile["preferred_categories"] = _json_loads(profile.get("preferred_categories"), [])
            profile["preferred_brands"] = _json_loads(profile.get("preferred_brands"), [])
            profile["rejected_brands"] = _json_loads(profile.get("rejected_brands"), [])
            profile["explicit_spec_preferences"] = _json_loads(
                profile.get("explicit_spec_preferences"), {})
            return profile
        finally:
            conn.close()


def get_or_create_profile(user_id: str) -> Dict[str, Any]:
    existing = get_profile(user_id)
    if existing is not None:
        return existing
    now = db.utcnow_iso() if hasattr(db, "utcnow_iso") else _now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            conn.execute(
                """
                INSERT INTO ultra_buyer_profiles
                (user_id, preferred_categories, preferred_brands, rejected_brands,
                 budget_sensitivity, performance_priority, explicit_spec_preferences,
                 personalization_enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id, "[]", "[]", "[]", "medium", "balanced", "{}", 1,
                    now, now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return dict(_DEFAULT_PROFILE, user_id=user_id, created_at=now, updated_at=now)


def update_profile(user_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
    profile = get_or_create_profile(user_id)
    allowed = {
        "preferred_categories": "preferred_categories",
        "preferred_brands": "preferred_brands",
        "rejected_brands": "rejected_brands",
        "budget_sensitivity": "budget_sensitivity",
        "performance_priority": "performance_priority",
        "explicit_spec_preferences": "explicit_spec_preferences",
    }
    new_values: Dict[str, str] = {}
    for key, column in allowed.items():
        if key not in updates or updates[key] is None:
            continue
        if key in ("preferred_categories", "preferred_brands", "rejected_brands"):
            items = updates[key]
            if isinstance(items, list):
                new_values[column] = _json_dumps([str(i) for i in items])
            elif isinstance(items, str):
                new_values[column] = _json_dumps(
                    [i.strip() for i in items.split(",") if i.strip()])
        elif key == "explicit_spec_preferences":
            if isinstance(updates[key], dict):
                new_values[column] = _json_dumps(updates[key])
        elif key == "budget_sensitivity":
            val = str(updates[key]).strip().lower()
            new_values[column] = val
        elif key == "performance_priority":
            val = str(updates[key]).strip().lower()
            new_values[column] = val

    columns = ", ".join(f"{c} = ?" for c in new_values)
    values = list(new_values.values())
    if not columns:
        return get_profile(user_id) or profile
    now = _now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            conn.execute(
                f"UPDATE ultra_buyer_profiles SET {columns}, updated_at = ? WHERE user_id = ?",
                (*values, now, user_id),
            )
            conn.commit()
        finally:
            conn.close()
    return get_profile(user_id) or profile


def reset_profile(user_id: str) -> Dict[str, Any]:
    profile = get_or_create_profile(user_id)
    now = _now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            conn.execute(
                """
                UPDATE ultra_buyer_profiles SET
                    preferred_categories = '[]', preferred_brands = '[]',
                    rejected_brands = '[]', budget_sensitivity = 'medium',
                    performance_priority = 'balanced',
                    explicit_spec_preferences = '{}', personalization_enabled = 1,
                    updated_at = ?
                WHERE user_id = ?
                """,
                (now, user_id),
            )
            conn.commit()
        finally:
            conn.close()
    return get_profile(user_id) or dict(
        _DEFAULT_PROFILE, user_id=user_id, created_at=profile.get("created_at"),
        updated_at=now)


def toggle_profile(user_id: str, enabled: bool) -> Dict[str, Any]:
    profile = get_or_create_profile(user_id)
    now = _now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            conn.execute(
                "UPDATE ultra_buyer_profiles SET personalization_enabled = ?, updated_at = ? WHERE user_id = ?",
                (1 if enabled else 0, now, user_id),
            )
            conn.commit()
        finally:
            conn.close()
    return get_profile(user_id) or profile


# ---------------------------------------------------------------------------
# Engine 2 / Engine 7: verified purchase costs
# ---------------------------------------------------------------------------
def upsert_offer_costs(offer_id: str, costs: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    now = _now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            conn.execute(
                """
                INSERT INTO offer_costs
                (offer_id, listed_price, delivery_fee, platform_fee, mandatory_fees,
                 verified_coupons, verified_bank_offers, cashback_amount, cashback_type,
                 last_verified_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(offer_id) DO UPDATE SET
                    listed_price = excluded.listed_price,
                    delivery_fee = excluded.delivery_fee,
                    platform_fee = excluded.platform_fee,
                    mandatory_fees = excluded.mandatory_fees,
                    verified_coupons = excluded.verified_coupons,
                    verified_bank_offers = excluded.verified_bank_offers,
                    cashback_amount = excluded.cashback_amount,
                    cashback_type = excluded.cashback_type,
                    last_verified_at = excluded.last_verified_at
                """,
                (
                    offer_id,
                    costs.get("listed_price"),
                    costs.get("delivery_fee"),
                    costs.get("platform_fee"),
                    _json_dumps(costs.get("mandatory_fees") or []),
                    _json_dumps(costs.get("verified_coupons") or []),
                    _json_dumps(costs.get("verified_bank_offers") or []),
                    costs.get("cashback_amount"),
                    costs.get("cashback_type"),
                    costs.get("last_verified_at") or now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return get_offer_costs(offer_id)


def get_offer_costs(offer_id: str) -> Optional[Dict[str, Any]]:
    with db._lock:
        conn = db.get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM offer_costs WHERE offer_id = ?", (offer_id,)
            ).fetchone()
            if row is None:
                return None
            costs = dict(row)
            costs["mandatory_fees"] = _json_loads(costs.get("mandatory_fees"), [])
            costs["verified_coupons"] = _json_loads(costs.get("verified_coupons"), [])
            costs["verified_bank_offers"] = _json_loads(costs.get("verified_bank_offers"), [])
            return costs
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Engine 3: verified policies
# ---------------------------------------------------------------------------
def upsert_offer_policies(offer_id: str, policies: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    now = _now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            conn.execute(
                """
                INSERT INTO offer_policies
                (offer_id, warranty_months, warranty_coverage, warranty_verified,
                 return_window_days, replacement_allowed, refund_allowed, policy_verified,
                 seller_name, seller_rating, fulfillment_type, last_verified_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(offer_id) DO UPDATE SET
                    warranty_months = excluded.warranty_months,
                    warranty_coverage = excluded.warranty_coverage,
                    warranty_verified = excluded.warranty_verified,
                    return_window_days = excluded.return_window_days,
                    replacement_allowed = excluded.replacement_allowed,
                    refund_allowed = excluded.refund_allowed,
                    policy_verified = excluded.policy_verified,
                    seller_name = excluded.seller_name,
                    seller_rating = excluded.seller_rating,
                    fulfillment_type = excluded.fulfillment_type,
                    last_verified_at = excluded.last_verified_at
                """,
                (
                    offer_id,
                    policies.get("warranty_months"),
                    policies.get("warranty_coverage"),
                    1 if policies.get("warranty_verified") else 0,
                    policies.get("return_window_days"),
                    1 if policies.get("replacement_allowed") is True else (
                        0 if policies.get("replacement_allowed") is False else None),
                    1 if policies.get("refund_allowed") is True else (
                        0 if policies.get("refund_allowed") is False else None),
                    1 if policies.get("policy_verified") else 0,
                    policies.get("seller_name"),
                    policies.get("seller_rating"),
                    policies.get("fulfillment_type"),
                    policies.get("last_verified_at") or now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return get_offer_policies(offer_id)


def get_offer_policies(offer_id: str) -> Optional[Dict[str, Any]]:
    with db._lock:
        conn = db.get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM offer_policies WHERE offer_id = ?", (offer_id,)
            ).fetchone()
            if row is None:
                return None
            policies = dict(row)
            policies["warranty_verified"] = bool(policies.get("warranty_verified"))
            policies["policy_verified"] = bool(policies.get("policy_verified"))
            for key in ("replacement_allowed", "refund_allowed"):
                if policies.get(key) is not None:
                    policies[key] = bool(policies[key])
            return policies
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Engine 5: cart optimization state
# ---------------------------------------------------------------------------
def create_cart(
    user_id: str,
    target_budget: Optional[float] = None,
    strategy: Optional[str] = None,
    items: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    now = _now_iso()
    items = items or []
    with db._lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO ultra_carts
                (user_id, target_budget, status, strategy,
                 total_upfront_payable, potential_effective_cost, created_at, updated_at)
                VALUES (?, ?, 'active', ?, 0.0, 0.0, ?, ?)
                """,
                (user_id, target_budget, strategy, now, now),
            )
            cart_id = cur.lastrowid
            for item in items:
                conn.execute(
                    """
                    INSERT INTO ultra_cart_items
                    (cart_id, source_product_id, product_id, offer_id, quantity,
                     min_spec_requirements, line_upfront_payable, line_effective_cost,
                     created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cart_id,
                        item.get("source_product_id"),
                        item.get("product_id"),
                        item.get("offer_id"),
                        int(item.get("quantity") or 1),
                        _json_dumps(item.get("min_spec_requirements") or {}),
                        item.get("line_upfront_payable"),
                        item.get("line_effective_cost"),
                        now,
                    ),
                )
            conn.commit()
        finally:
            conn.close()
    return get_cart(cart_id)


def get_cart(cart_id: int) -> Dict[str, Any]:
    with db._lock:
        conn = db.get_conn()
        try:
            cart = conn.execute(
                "SELECT * FROM ultra_carts WHERE id = ?", (cart_id,)
            ).fetchone()
            if cart is None:
                return {}
            rows = conn.execute(
                "SELECT * FROM ultra_cart_items WHERE cart_id = ?", (cart_id,)
            ).fetchall()
            data = dict(cart)
            data["items"] = []
            for r in rows:
                item = dict(r)
                item["min_spec_requirements"] = _json_loads(
                    item.get("min_spec_requirements"), {})
                data["items"].append(item)
            return data
        finally:
            conn.close()


def update_cart_totals(cart_id: int, upfront: float, effective: float) -> None:
    now = _now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            conn.execute(
                "UPDATE ultra_carts SET total_upfront_payable = ?, potential_effective_cost = ?, updated_at = ? WHERE id = ?",
                (upfront, effective, now, cart_id),
            )
            conn.commit()
        finally:
            conn.close()


def list_carts(user_id: str, limit: int = 10) -> List[Dict[str, Any]]:
    rows = []
    with db._lock:
        conn = db.get_conn()
        try:
            carts = conn.execute(
                "SELECT id FROM ultra_carts WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            for c in carts:
                rows.append(get_cart(c["id"]))
        finally:
            conn.close()
    return rows


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()