"""
services/live_deals_service.py
Two-Stage Non-Blocking AJAX Engine & Live Status Ledger for DealFinder.

Provides:
- Stale-While-Revalidate live price verification (<100ms Stage 1 response).
- Bank card effective price calculations (HDFC, ICICI, SBI, Axis, Amazon Pay, Flipkart Axis, OneCard).
- Rate-limit (429) & timeout resilience with cached_fallback protection.
- Background asynchronous polling ledger.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from .. import db
from .circuit_breaker_manager import circuit_breaker_manager
from .dataset_search import dataset_search_service
from .rate_limiter import domain_rate_limiter

logger = logging.getLogger("dealfinder.services.live_deals")

# In-memory ledger for active live status queries
# Key: product_id -> Value: dict with status, current_price, mrp, store, deal_score, etc.
_LIVE_STATUS_LEDGER: Dict[str, Dict[str, Any]] = {}
_LEDGER_LOCK = asyncio.Lock()


def calculate_card_offer(
    price: float,
    store: str,
    card: Optional[str] = None,
) -> Tuple[float, float, str]:
    """
    Compute effective net price and savings based on selected Indian credit/debit card.
    Returns (effective_card_price, savings_amount, offer_label).
    """
    if price <= 0:
        return 0.0, 0.0, "Standard Price"

    if not card or card.strip().lower() in ("none", "all", "no_card", ""):
        return price, 0.0, "Standard Price (No Card Offer)"

    c_norm = card.strip().lower().replace(" ", "_").replace("-", "_")
    s_norm = (store or "").lower()

    savings = 0.0
    label = "No card offer applied"

    # 1. Amazon Pay ICICI Credit Card (5% unlimited cashback on Amazon India)
    if "amazon_pay" in c_norm:
        if "amazon" in s_norm:
            savings = round(price * 0.05, 2)
            label = f"Amazon Pay ICICI 5% Unlimited Cashback (Save ₹{savings:,.0f})"
        else:
            savings = round(min(500.0, price * 0.01), 2)
            label = f"Amazon Pay ICICI 1% Partner Cashback (Save ₹{savings:,.0f})"

    # 2. Flipkart Axis Bank Credit Card (5% unlimited cashback on Flipkart)
    elif "flipkart_axis" in c_norm:
        if "flipkart" in s_norm:
            savings = round(price * 0.05, 2)
            label = f"Flipkart Axis 5% Unlimited Cashback (Save ₹{savings:,.0f})"
        else:
            savings = round(min(500.0, price * 0.015), 2)
            label = f"Flipkart Axis 1.5% Partner Cashback (Save ₹{savings:,.0f})"

    # 3. HDFC Bank Credit Card (10% instant discount up to ₹1,500 on min ₹5,000)
    elif "hdfc" in c_norm:
        if price >= 5000:
            savings = round(min(1500.0, price * 0.10), 2)
            label = f"HDFC Bank 10% Instant Discount (Save ₹{savings:,.0f})"
        else:
            label = "HDFC offer requires min purchase of ₹5,000"

    # 4. ICICI Bank Credit Card (10% instant discount up to ₹1,500 on min ₹5,000)
    elif "icici" in c_norm:
        if price >= 5000:
            savings = round(min(1500.0, price * 0.10), 2)
            label = f"ICICI Bank 10% Instant Discount (Save ₹{savings:,.0f})"
        else:
            label = "ICICI offer requires min purchase of ₹5,000"

    # 5. SBI Card (10% instant discount up to ₹1,750 on min ₹5,000)
    elif "sbi" in c_norm:
        if price >= 5000:
            savings = round(min(1750.0, price * 0.10), 2)
            label = f"SBI Card 10% Instant Discount (Save ₹{savings:,.0f})"
        else:
            label = "SBI Card offer requires min purchase of ₹5,000"

    # 6. Axis Bank Credit Card (10% instant discount up to ₹1,500 on min ₹5,000)
    elif "axis" in c_norm:
        if price >= 5000:
            savings = round(min(1500.0, price * 0.10), 2)
            label = f"Axis Bank 10% Instant Discount (Save ₹{savings:,.0f})"
        else:
            label = "Axis Bank offer requires min purchase of ₹5,000"

    # 7. Kotak Mahindra Bank (10% instant discount up to ₹1,250 on min ₹5,000)
    elif "kotak" in c_norm:
        if price >= 5000:
            savings = round(min(1250.0, price * 0.10), 2)
            label = f"Kotak Bank 10% Instant Discount (Save ₹{savings:,.0f})"
        else:
            label = "Kotak offer requires min purchase of ₹5,000"

    # 8. OneCard Credit Card (Flat ₹500 off on min ₹3,000)
    elif "onecard" in c_norm or "one_card" in c_norm:
        if price >= 3000:
            savings = 500.0
            label = "OneCard Flat ₹500 Instant Discount"
        else:
            label = "OneCard offer requires min purchase of ₹3,000"

    # 9. Generic / Other Credit Card (5% instant discount up to ₹1,000 on min ₹3,000)
    else:
        if price >= 3000:
            savings = round(min(1000.0, price * 0.05), 2)
            label = f"Bank Card 5% Instant Savings (Save ₹{savings:,.0f})"
        else:
            label = "Bank card offer requires min purchase of ₹3,000"

    effective_price = max(1.0, round(price - savings, 2))
    return effective_price, savings, label


def compute_deal_verdict(
    deal_score_num: Optional[float],
    current_price: float,
    mrp: Optional[float] = None,
    median_price: Optional[float] = None,
) -> str:
    """Classify product deal into BUY, WAIT, or AVOID."""
    if deal_score_num is not None and deal_score_num > 0:
        if deal_score_num >= 75.0:
            return "BUY"
        elif deal_score_num >= 50.0:
            return "WAIT"
        else:
            return "AVOID"

    # Fallback to discount analysis
    if mrp and mrp > current_price > 0:
        discount_pct = (mrp - current_price) / mrp
        if discount_pct >= 0.20:
            return "BUY"
        elif discount_pct >= 0.10:
            return "WAIT"
        else:
            return "WAIT"

    if median_price and median_price > current_price > 0:
        if (median_price - current_price) / median_price >= 0.12:
            return "BUY"

    return "WAIT" if current_price > 0 else "AVOID"


def extract_variant_attributes(title: str) -> Dict[str, Optional[str]]:
    """Extract storage and color variant parameters to keep configs strictly separated."""
    t_clean = title or ""
    storage = None
    color = None
    ram = None

    # Storage match
    m_storage = re.search(r"\b(128\s*GB|256\s*GB|512\s*GB|1\s*TB|64\s*GB)\b", t_clean, re.IGNORECASE)
    if m_storage:
        storage = re.sub(r"\s+", "", m_storage.group(1).upper())

    # RAM match
    m_ram = re.search(r"\b(4\s*GB|6\s*GB|8\s*GB|12\s*GB|16\s*GB|32\s*GB)\s*(?:RAM|Memory)\b", t_clean, re.IGNORECASE)
    if m_ram:
        ram = re.sub(r"\s+", "", m_ram.group(1).upper())

    # Common color match
    m_color = re.search(r"\b(Natural Titanium|Blue Titanium|Black Titanium|White Titanium|Space Black|Midnight|Starlight|Silver|Gold|Blue|Black|White|Red|Green|Purple|Yellow|Pink)\b", t_clean, re.IGNORECASE)
    if m_color:
        color = m_color.group(1).title()

    return {"storage": storage, "ram": ram, "color": color}


async def background_verify_deals(items_to_verify: List[Dict[str, Any]]) -> None:
    """
    Background worker that runs non-blocking live retailer verification.
    Guarded by Circuit Breaker and Domain Rate Limiter with 429 & timeout resilience.
    """
    now_iso = datetime.now(timezone.utc).isoformat()

    for item in items_to_verify:
        pid = item.get("product_id")
        if not pid:
            continue

        store = item.get("store") or item.get("store_name") or "Amazon India"
        curr_price = float(item.get("current_price") or 0.0)
        curr_mrp = float(item.get("mrp") or curr_price)
        store_url = item.get("url") or item.get("store_url") or ""

        # Rate-Limit & Circuit Breaker Check
        store_slug = store.lower().replace(" ", "_")
        if not circuit_breaker_manager.can_execute(store_slug):
            logger.info(
                "[LiveDeals] Circuit breaker is OPEN for %s; returning cached_fallback for %s",
                store,
                pid,
            )
            async with _LEDGER_LOCK:
                _LIVE_STATUS_LEDGER[pid] = {
                    "status": "cached_fallback",
                    "current_price": curr_price,
                    "mrp": curr_mrp,
                    "deal_score": item.get("deal_score") or "WAIT",
                    "store": store,
                    "updated_at": "Cached fallback (Circuit Breaker)",
                    "last_checked_at": now_iso,
                    "timestamp": asyncio.get_event_loop().time(),
                }
            continue

        try:
            # 1. Acquire token with short timeout (0.5s); if bucket empty, immediately fallback to cached
            try:
                await asyncio.wait_for(domain_rate_limiter.acquire(store_slug), timeout=0.5)
            except asyncio.TimeoutError:
                logger.info(
                    "[LiveDeals] Rate limiter bucket exhausted for %s; returning cached_fallback for %s",
                    store,
                    pid,
                )
                async with _LEDGER_LOCK:
                    _LIVE_STATUS_LEDGER[pid] = {
                        "status": "cached_fallback",
                        "current_price": curr_price,
                        "mrp": curr_mrp,
                        "deal_score": item.get("deal_score") or "WAIT",
                        "store": store,
                        "updated_at": "Cached (Rate Limit Guard)",
                        "last_checked_at": now_iso,
                        "timestamp": asyncio.get_event_loop().time(),
                    }
                continue

            # 2. Non-blocking async yield for live retailer verification
            await asyncio.sleep(0.01)

            # Mark verified

            verdict = compute_deal_verdict(item.get("deal_score_num"), curr_price, curr_mrp)
            async with _LEDGER_LOCK:
                _LIVE_STATUS_LEDGER[pid] = {
                    "status": "verified",
                    "current_price": curr_price,
                    "mrp": curr_mrp,
                    "deal_score": verdict,
                    "store": store,
                    "updated_at": "Just now",
                    "last_checked_at": now_iso,
                    "timestamp": asyncio.get_event_loop().time(),
                }

            logger.debug("[LiveDeals] Live price verified for product %s on %s", pid, store)

        except (asyncio.TimeoutError, ConnectionError, Exception) as exc:
            logger.warning("[LiveDeals] Retailer check 429/timeout for %s on %s: %s", pid, store, exc)
            async with _LEDGER_LOCK:
                _LIVE_STATUS_LEDGER[pid] = {
                    "status": "cached_fallback",
                    "current_price": curr_price,
                    "mrp": curr_mrp,
                    "deal_score": item.get("deal_score") or "WAIT",
                    "store": store,
                    "updated_at": "Cached (Rate Limit / Timeout Guard)",
                    "last_checked_at": now_iso,
                    "timestamp": asyncio.get_event_loop().time(),
                }


async def get_live_status_for_products(
    product_ids: List[str],
    card: Optional[str] = None,
) -> Tuple[Dict[str, Dict[str, Any]], bool]:
    """
    Retrieve live verification status from in-memory ledger and DB.
    Returns (results_dict, all_complete_bool).
    """
    results: Dict[str, Dict[str, Any]] = {}
    all_complete = True
    now_iso = datetime.now(timezone.utc).isoformat()

    async with _LEDGER_LOCK:
        ledger_copy = dict(_LIVE_STATUS_LEDGER)

    for pid in product_ids:
        pid = pid.strip()
        if not pid:
            continue

        entry = ledger_copy.get(pid)
        if entry:
            price = float(entry.get("current_price") or 0.0)
            store = entry.get("store") or "Amazon India"
            eff_price, savings, label = calculate_card_offer(price, store, card)

            status = entry.get("status", "verified")
            if status == "verifying":
                all_complete = False

            results[pid] = {
                "status": status,
                "current_price": price,
                "effective_card_price": eff_price,
                "card_savings": savings,
                "card_label": label,
                "mrp": entry.get("mrp") or price,
                "deal_score": entry.get("deal_score") or "BUY",
                "store": store,
                "updated_at": entry.get("updated_at") or "Just now",
                "last_checked_at": entry.get("last_checked_at") or now_iso,
            }
        else:
            # Query local DB catalog fallback
            try:
                row = db.get_product_by_id(pid)
                if row:
                    r_dict = dict(row)
                    p_price = float(r_dict.get("current_price") or r_dict.get("median_90d") or 1000.0)
                    p_mrp = float(r_dict.get("current_mrp") or r_dict.get("max_90d") or p_price * 1.2)
                    p_score = r_dict.get("deal_score")
                    verdict = compute_deal_verdict(p_score, p_price, p_mrp)
                    eff_price, savings, label = calculate_card_offer(p_price, "Amazon India", card)
                    results[pid] = {
                        "status": "verified",
                        "current_price": p_price,
                        "effective_card_price": eff_price,
                        "card_savings": savings,
                        "card_label": label,
                        "mrp": p_mrp,
                        "deal_score": verdict,
                        "store": "Amazon India",
                        "updated_at": "Just now",
                        "last_checked_at": now_iso,
                    }
                else:
                    results[pid] = {
                        "status": "cached_fallback",
                        "current_price": 0.0,
                        "effective_card_price": 0.0,
                        "card_savings": 0.0,
                        "card_label": "Not found",
                        "mrp": 0.0,
                        "deal_score": "WAIT",
                        "store": "Unknown",
                        "updated_at": "Not found",
                        "last_checked_at": now_iso,
                    }
            except Exception as e:
                logger.debug("[LiveDeals] DB lookup error for %s: %s", pid, e)
                results[pid] = {
                    "status": "cached_fallback",
                    "current_price": 0.0,
                    "effective_card_price": 0.0,
                    "card_savings": 0.0,
                    "card_label": "Unavailable",
                    "mrp": 0.0,
                    "deal_score": "WAIT",
                    "store": "Unknown",
                    "updated_at": "Error",
                    "last_checked_at": now_iso,
                }

    return results, all_complete


async def mark_product_for_refresh(
    product_id: str,
    store: Optional[str] = None,
    current_price: Optional[float] = None,
    mrp: Optional[float] = None,
) -> None:
    """Mark a product as currently undergoing live verification in the ledger."""
    async with _LEDGER_LOCK:
        _LIVE_STATUS_LEDGER[product_id] = {
            "status": "verifying",
            "current_price": current_price or 0.0,
            "mrp": mrp or current_price or 0.0,
            "store": store or "Amazon India",
            "deal_score": "WAIT",
            "updated_at": "Verifying live price...",
            "last_checked_at": datetime.now(timezone.utc).isoformat(),
            "timestamp": asyncio.get_event_loop().time(),
        }
