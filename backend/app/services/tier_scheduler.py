"""
Tier-Based Product Price Refresh Scheduler (FREE: 24h, PRO: 8h, ULTRA: 3h).

Design guarantees:
1. Enforces plan-specific intervals on the backend (FREE: 24h, PRO: 8h, ULTRA: 3h).
2. Stores last successful price observation and next eligible refresh time in SQLite.
3. Shares observations between users tracking the same product (no duplicate retailer calls).
4. Deduplicates concurrent refresh requests using in-flight task tracking.
5. Staggers due refresh jobs and respects retailer rate limits and circuit breakers.
6. Preserves last known valid prices and observation timestamps on failures.
7. Persists state across backend restarts via SQLite.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any, Dict, List, Optional

from .. import db
from ..config import settings
from ..models import NormalizedOffer, VariantResult
from ..orchestrator import run_search_with_fallback
from ..plans import (
    PLAN_FREE,
    PLAN_PRO,
    PLAN_ULTRA,
    get_tier_refresh_interval_hours,
)

logger = logging.getLogger("dealfinder.tier_scheduler")

_tier_refresh_lock = asyncio.Lock()
_in_flight_refreshes: Dict[str, asyncio.Future] = {}


async def refresh_variant_price(
    variant_key: str,
    force: bool = False,
) -> Dict[str, Any]:
    """Execute or deduplicate a single variant's price refresh across retailers.
    If a refresh is already in-flight for this variant, await and share the result.
    If force is False and variant is not yet due, return existing cached schedule.
    """
    clean_key = variant_key.strip()

    # 1. Deduplication of concurrent in-flight requests
    if clean_key in _in_flight_refreshes:
        logger.debug("[TIER SCHEDULER] Joining existing in-flight refresh for %s", clean_key)
        try:
            return await _in_flight_refreshes[clean_key]
        except Exception as e:
            return {"variant_key": clean_key, "success": False, "error": str(e)}

    # 2. Check existing schedule if not forced
    existing_sched = db.get_tracked_product_schedule(clean_key)
    if not force and existing_sched and existing_sched.get("next_eligible_refresh_at"):
        now_dt = datetime.now(timezone.utc)
        try:
            next_dt = datetime.fromisoformat(existing_sched["next_eligible_refresh_at"])
            if next_dt.tzinfo is None:
                next_dt = next_dt.replace(tzinfo=timezone.utc)
            # If not yet due and has a valid observation, return existing
            if now_dt < next_dt and existing_sched.get("last_observed_price") is not None:
                return {
                    "variant_key": clean_key,
                    "success": True,
                    "skipped_not_due": True,
                    "schedule": existing_sched,
                }
        except Exception:
            pass

    # 3. Create in-flight future
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    _in_flight_refreshes[clean_key] = future

    try:
        # Search query derived from canonical variant key
        query = clean_key.replace(":", " ").replace("-", " ").replace("|", " ").strip()
        search_resp = await run_search_with_fallback(query, use_cache=False)

        now_iso = datetime.now(timezone.utc).isoformat()
        matching_variant: Optional[VariantResult] = None
        for r in search_resp.results:
            if r.variant_key == clean_key:
                matching_variant = r
                break
        if matching_variant is None and search_resp.results:
            matching_variant = search_resp.results[0]

        retailer_obs: List[Dict[str, Any]] = []
        best_price: Optional[float] = None
        best_store: Optional[str] = None
        best_url: Optional[str] = None

        if matching_variant and matching_variant.best_offer:
            bo = matching_variant.best_offer.offer
            if bo.final_price > 0:
                best_price = bo.final_price
                best_store = bo.store_id
                best_url = bo.url

            for so in matching_variant.all_offers:
                o = so.offer
                if o.final_price > 0:
                    retailer_obs.append({
                        "store_id": o.store_id,
                        "price": o.final_price,
                        "url": o.url,
                        "availability": str(getattr(o.availability, "value", o.availability) or "in_stock"),
                    })

        # Check for rate limiting / errors from sources
        rate_limited = any(
            "rate limited" in err.lower() or "429" in err
            for err in search_resp.source_errors
        )

        if best_price is not None and best_price > 0:
            # 4a. Success: record verified observation
            sched = db.record_successful_refresh(
                variant_key=clean_key,
                price=best_price,
                store_id=best_store,
                url=best_url,
                retailer_observations=retailer_obs,
                now_iso=now_iso,
            )

            # Persist price history for charts & intel
            if best_store:
                try:
                    db.record_price_history_observation(
                        variant_key=clean_key,
                        store_id=best_store,
                        price=best_price,
                        observed_at=now_iso,
                        availability="in_stock",
                    )
                except Exception:
                    pass

            # Check user target alerts (Phase 3.2 & 9)
            _check_and_notify_users(clean_key, best_price, matching_variant)

            res = {
                "variant_key": clean_key,
                "success": True,
                "price": best_price,
                "store_id": best_store,
                "schedule": sched,
            }
            if not future.done():
                future.set_result(res)
            return res
        else:
            # 4b. Failed: retailer failed, blocked, or missing price
            err_msg = "Rate limit exceeded" if rate_limited else (
                search_resp.source_errors[0] if search_resp.source_errors else "No valid price found"
            )
            sched = db.record_failed_refresh(
                variant_key=clean_key,
                error=err_msg,
                retailer_observations=retailer_obs,
                now_iso=now_iso,
            )
            res = {
                "variant_key": clean_key,
                "success": False,
                "error": err_msg,
                "rate_limited": rate_limited,
                "schedule": sched,
            }
            if not future.done():
                future.set_result(res)
            return res

    except Exception as exc:
        logger.exception("[TIER SCHEDULER] Refresh error for %s", clean_key)
        now_iso = datetime.now(timezone.utc).isoformat()
        sched = db.record_failed_refresh(
            variant_key=clean_key,
            error=str(exc),
            now_iso=now_iso,
        )
        res = {
            "variant_key": clean_key,
            "success": False,
            "error": str(exc),
            "schedule": sched,
        }
        if not future.done():
            future.set_result(res)
        return res
    finally:
        _in_flight_refreshes.pop(clean_key, None)


def _check_and_notify_users(variant_key: str, curr_price: float, candidate: Optional[VariantResult] = None) -> None:
    """Check all users tracking this variant against their target prices and enqueue alerts."""
    try:
        now_dt = datetime.now(timezone.utc)
        tracked_records = db.get_all_tracked_products()
        for tr in tracked_records:
            if tr.get("variant_key") != variant_key:
                continue
            tgt = tr.get("target_price")
            if tgt is not None and curr_price <= tgt:
                last_p = tr.get("last_alerted_price")
                last_at = tr.get("last_alerted_at")
                cd_mins = tr.get("cooldown_minutes") or 1440

                should_alert = False
                if last_p is None:
                    should_alert = True
                elif curr_price < last_p:
                    should_alert = True
                else:
                    if last_at:
                        try:
                            last_dt = datetime.fromisoformat(last_at)
                            if (now_dt - last_dt).total_seconds() >= (cd_mins * 60):
                                should_alert = True
                        except Exception:
                            should_alert = True
                    else:
                        should_alert = True

                if should_alert:
                    title = candidate.canonical_title if candidate else variant_key.replace("|", " ")
                    store_name = candidate.best_offer.offer.store_name if (candidate and candidate.best_offer) else "Retailer"
                    msg = f"Price drop alert: {title} dropped to ₹{curr_price:,.0f} at {store_name} (target: ₹{tgt:,.0f})"
                    db.enqueue_notification(user_id=tr["user_id"], variant_key=variant_key, message=msg)
                    db.update_tracked_alert(user_id=tr["user_id"], variant_key=variant_key, alerted_price=curr_price)
    except Exception as e:
        logger.debug("[TIER SCHEDULER] Alert check error: %s", e)


async def refresh_due_tracked_products(max_batch: int = 20) -> Dict[str, Any]:
    """Queue due products and stagger refresh jobs respecting retailer rate limits.
    Prevents overlapping execution via in-process lock and distributed db lock.
    """
    if _tier_refresh_lock.locked():
        logger.info("[TIER SCHEDULER] Refresh job already running in-process; skipping overlap.")
        return {"status": "skipped", "reason": "already_running"}

    worker_id = f"tier-refresh-{datetime.now(timezone.utc).strftime('%H%M%S')}"
    lock_acquired = db.acquire_scheduler_lock(
        lock_name="tier_price_refresh",
        locked_by=worker_id,
        lease_seconds=300,
    )
    if not lock_acquired:
        logger.info("[TIER SCHEDULER] Database lock tier_price_refresh held by another worker; skipping.")
        return {"status": "skipped", "reason": "lock_held"}

    async with _tier_refresh_lock:
        try:
            now_iso = datetime.now(timezone.utc).isoformat()
            due_items = db.get_due_tracked_product_schedules(now_iso=now_iso, limit=max_batch)
            if not due_items:
                # Also ensure any newly tracked products without a schedule row are initialized
                tracked_keys = db.get_tracked_variant_keys()
                for tk in tracked_keys:
                    if not db.get_tracked_product_schedule(tk):
                        db.recalculate_tracked_product_schedule(tk)
                due_items = db.get_due_tracked_product_schedules(now_iso=now_iso, limit=max_batch)

            if not due_items:
                return {"status": "completed", "total_due": 0, "refreshed": 0, "failed": 0}

            logger.info("[TIER SCHEDULER] Starting refresh sweep for %d due tracked products...", len(due_items))

            refreshed_count = 0
            failed_count = 0
            results = []

            # Stagger jobs to respect retailer rate limits
            for idx, item in enumerate(due_items):
                v_key = item["variant_key"]
                if idx > 0:
                    # Stagger requests by 0.5s to prevent concurrent bursts against stores
                    await asyncio.sleep(0.5)

                res = await refresh_variant_price(variant_key=v_key, force=True)
                results.append(res)
                if res.get("success"):
                    refreshed_count += 1
                else:
                    failed_count += 1

            logger.info(
                "[TIER SCHEDULER] Finished refresh sweep: %d succeeded, %d failed out of %d due.",
                refreshed_count, failed_count, len(due_items)
            )

            return {
                "status": "completed",
                "total_due": len(due_items),
                "refreshed": refreshed_count,
                "failed": failed_count,
                "results": results,
            }
        finally:
            db.release_scheduler_lock("tier_price_refresh", worker_id)
