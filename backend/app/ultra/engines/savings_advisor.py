"""
Engine 7 / Feature 7 — ULTRA 'How Can I Pay Less?' Savings Advisor.

Deterministic, evidence-based savings advisor that inspects:
1. Cross-retailer price arbitrage for the identical verified variant.
2. Verified instant coupon discounts.
3. Verified instant payment/bank card promotions.
4. Verified delivery cost advantages.
5. Eligible cashback, wallet rewards, and post-purchase rebates.

Strict rule:
- Guaranteed upfront savings (reduces amount paid at checkout) are strictly
  separated from Potential/Future savings (conditional cashback, delayed rebates).
- No invented coupon codes, amounts, or fictitious savings.
- If no verified savings exist, reports honest empty result with checked sources.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def build_savings_advice(
    product_row: Optional[Dict[str, Any]],
    offer_row: Optional[Dict[str, Any]],
    all_offers: Optional[List[Dict[str, Any]]] = None,
    costs_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Build evidence-based upfront and potential savings breakdown.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    guaranteed_savings: List[Dict[str, Any]] = []
    potential_savings: List[Dict[str, Any]] = []

    checked_sources: List[str] = []
    if offer_row and offer_row.get("store_name"):
        checked_sources.append(offer_row["store_name"])
    if all_offers:
        for o in all_offers:
            s_name = o.get("store_name") or o.get("store_id")
            if s_name and s_name not in checked_sources:
                checked_sources.append(s_name)

    if not product_row or not offer_row:
        return {
            "status": "DATA_UNAVAILABLE",
            "message": "Product or offer reference not found in verified catalog.",
            "guaranteed_savings": [],
            "total_guaranteed_savings": 0.0,
            "potential_savings": [],
            "total_potential_savings": 0.0,
            "checked_sources": checked_sources,
            "generated_at": now_iso,
        }

    current_price = offer_row.get("current_price")
    current_store = offer_row.get("store_name") or offer_row.get("store_id") or "Selected Store"
    current_url = offer_row.get("url")

    # 1. Cross-retailer price arbitrage on identical variant
    if current_price is not None and all_offers:
        cheaper_siblings = [
            o for o in all_offers
            if o.get("offer_id") != offer_row.get("offer_id")
            and o.get("current_price") is not None
            and float(o["current_price"]) < float(current_price)
        ]
        cheaper_siblings.sort(key=lambda o: float(o["current_price"]))
        for sibling in cheaper_siblings[:3]:  # Top 3 cheaper stores
            diff = round(float(current_price) - float(sibling["current_price"]), 2)
            if diff > 0.01:
                sib_store = sibling.get("store_name") or sibling.get("store_id") or "Alternate Store"
                last_seen = (
                    sibling.get("last_seen_at")
                    or sibling.get("fetched_at")
                    or sibling.get("first_seen_at")
                )
                guaranteed_savings.append({
                    "category": "LOWER_SELLING_PRICE",
                    "action": f"Buy at {sib_store} instead of {current_store}",
                    "retailer": sib_store,
                    "amount": diff,
                    "currency": "INR",
                    "eligibility_conditions": "Direct selling price at verified retailer for the identical product variant",
                    "source_url": sibling.get("url"),
                    "last_checked_time": last_seen,
                    "status": "VERIFIED",
                })

    # 2. Verified instant coupon discounts from offer_costs
    if costs_row:
        coupons = costs_row.get("verified_coupons") or []
        for c in coupons:
            if not isinstance(c, dict):
                continue
            amt = c.get("discount_amount") or c.get("amount")
            # If percentage discount, compute from current_price deterministically
            if amt is None and c.get("discount_pct") and current_price:
                pct = float(c["discount_pct"])
                raw_amt = float(current_price) * (pct / 100.0)
                max_d = c.get("max_discount")
                amt = min(raw_amt, float(max_d)) if max_d else raw_amt

            if amt is not None:
                try:
                    f_amt = round(float(amt), 2)
                except (ValueError, TypeError):
                    f_amt = 0.0
                if f_amt > 0:
                    code = c.get("code") or "INSTANT_VOUCHER"
                    guaranteed_savings.append({
                        "category": "INSTANT_COUPON",
                        "action": f"Apply promo code '{code}' at checkout",
                        "retailer": current_store,
                        "amount": f_amt,
                        "currency": "INR",
                        "eligibility_conditions": c.get("conditions") or c.get("description") or "Verified coupon code applied before payment",
                        "source_url": current_url,
                        "last_checked_time": costs_row.get("last_verified_at"),
                        "status": "VERIFIED",
                    })

        # 3. Verified bank / payment promotions
        bank_offers = costs_row.get("verified_bank_offers") or []
        for b in bank_offers:
            if not isinstance(b, dict):
                continue
            amt = b.get("discount_amount") or b.get("amount")
            if amt is None and b.get("discount_pct") and current_price:
                pct = float(b["discount_pct"])
                raw_amt = float(current_price) * (pct / 100.0)
                max_d = b.get("max_discount")
                amt = min(raw_amt, float(max_d)) if max_d else raw_amt

            is_instant = bool(b.get("is_instant", True))
            bank_name = b.get("bank") or b.get("payment_method") or "Eligible Bank Card"

            if amt is not None:
                try:
                    f_amt = round(float(amt), 2)
                except (ValueError, TypeError):
                    f_amt = 0.0

                if f_amt > 0:
                    if is_instant:
                        guaranteed_savings.append({
                            "category": "INSTANT_BANK_DISCOUNT",
                            "action": f"Pay with {bank_name} at checkout",
                            "retailer": current_store,
                            "amount": f_amt,
                            "currency": "INR",
                            "eligibility_conditions": b.get("conditions") or b.get("eligibility") or f"Instant discount applied on eligible {bank_name} transaction",
                            "source_url": current_url,
                            "last_checked_time": costs_row.get("last_verified_at"),
                            "status": "VERIFIED",
                        })
                    else:
                        potential_savings.append({
                            "category": "DEFERRED_BANK_CASHBACK",
                            "action": f"Pay with {bank_name} to earn statement cashback",
                            "retailer": current_store,
                            "amount": f_amt,
                            "currency": "INR",
                            "eligibility_conditions": b.get("conditions") or "Credited to card statement in 60-90 business days; subject to issuer terms",
                            "source_url": current_url,
                            "last_checked_time": costs_row.get("last_verified_at"),
                            "status": "CONDITIONAL",
                        })

        # 4. Verified cashback & reward points
        cb_amt = costs_row.get("cashback_amount")
        if cb_amt is not None:
            try:
                f_cb = round(float(cb_amt), 2)
            except (ValueError, TypeError):
                f_cb = 0.0
            if f_cb > 0:
                cb_type = costs_row.get("cashback_type") or "wallet_credit"
                potential_savings.append({
                    "category": "POTENTIAL_CASHBACK",
                    "action": f"Claim {cb_type.replace('_', ' ').title()} reward",
                    "retailer": current_store,
                    "amount": f_cb,
                    "currency": "INR",
                    "eligibility_conditions": "Post-purchase credit; verified upon order delivery and return window completion",
                    "source_url": current_url,
                    "last_checked_time": costs_row.get("last_verified_at"),
                    "status": "CONDITIONAL",
                })

    tot_guaranteed = round(sum(s["amount"] for s in guaranteed_savings if s.get("amount")), 2)
    tot_potential = round(sum(s["amount"] for s in potential_savings if s.get("amount")), 2)

    has_savings = bool(guaranteed_savings or potential_savings)
    status = "VERIFIED" if has_savings else "NO_SAVINGS_FOUND"
    message = (
        f"Found ₹{tot_guaranteed:,.0f} in guaranteed upfront savings and ₹{tot_potential:,.0f} in potential rewards."
        if has_savings
        else f"No verified savings opportunity was found in the sources checked ({', '.join(checked_sources) or 'supported stores'})."
    )

    return {
        "status": status,
        "message": message,
        "product_id": product_row.get("product_id"),
        "product_name": product_row.get("canonical_title"),
        "selected_offer": {
            "offer_id": offer_row.get("offer_id"),
            "store_name": current_store,
            "listed_price": current_price,
            "url": current_url,
        },
        "guaranteed_savings": guaranteed_savings,
        "total_guaranteed_savings": tot_guaranteed,
        "potential_savings": potential_savings,
        "total_potential_savings": tot_potential,
        "checked_sources": checked_sources,
        "generated_at": now_iso,
    }
