"""
Interval-based automated deal discovery scan + broadcast, wired with APScheduler's AsyncIOScheduler.

The dedicated scheduler worker (`python -m app.worker`) owns the scheduler and
publishes a persistent heartbeat + scan state to SQLite (`scheduler_worker_state`)
so the separate FastAPI process can serve accurate GET /api/v1/scheduler/status
and scan-state data without shared in-memory state or cross-process IPC.

Cadence is controlled by `deal_scan_interval_minutes` (default 30 min; the
deployed API .env sets 10). Every cycle records metrics to SQLite
(`scheduler_runs` table) transparently for the FastAPI process.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

try:
    from telegram import Bot
    from telegram.constants import ParseMode
    from telegram.error import TelegramError
    TELEGRAM_AVAILABLE = True
except (ImportError, ModuleNotFoundError):
    Bot = None  # type: ignore
    ParseMode = None  # type: ignore
    TelegramError = Exception  # type: ignore
    TELEGRAM_AVAILABLE = False

from .. import db
from ..config import settings
from ..models import SchedulerStatus, VariantResult
from ..orchestrator import run_search, run_search_with_fallback
from ..bot.formatting import format_alert_card
from ..bot.keyboards import offer_keyboard
from .affiliate import get_affiliate_url
from .broadcast import deals_ready_to_broadcast, mark_results_seen

import asyncio
import hashlib
import os

from ..adapters.scrapers.base_scraper import ScrapeCachePolicy

logger = logging.getLogger("dealfinder.scheduler")

# Module-level status cache and lifecycle state
_scheduler_instance: Optional[AsyncIOScheduler] = None
_last_started_at: Optional[str] = None
_last_completed_at: Optional[str] = None
_last_success: Optional[bool] = None
_last_error: Optional[str] = None

_current_status: Optional[SchedulerStatus] = None
_scan_lock = asyncio.Lock()
_scan_state: str = "IDLE"  # IDLE, RUNNING, COMPLETED, FAILED


def is_scheduler_running() -> bool:
    return _scheduler_instance is not None and getattr(_scheduler_instance, "running", False)


def get_scan_state() -> str:
    """Current scan state, visible across processes.

    The worker publishes 'SCANNING' to the persistent worker-state row while a
    cycle is running, so the API process reports RUNNING for a scan it cannot
    see in its own memory. Falls back to the in-process state otherwise.
    """
    try:
        w = db.get_worker_state()
        if w and w.get("status") == "SCANNING":
            return "RUNNING"
    except Exception:
        pass
    return _scan_state


def persist_scanned_deals(results: list[VariantResult]) -> int:
    """Incrementally persist candidate deals, products, and offers to SQLite."""
    from ..scoring import compute_verified_discount, discount_tier
    saved_count = 0
    for r in results:
        try:
            best = r.best_offer
            offer = best.offer
            ver_pct, _ = compute_verified_discount(offer.final_price, best.history)
            disp_pct = best.fake_discount.advertised_discount_pct
            tier = discount_tier(disp_pct)
            aff_url, has_aff = get_affiliate_url(offer.store_id, offer.url)

            emp_ev = best.evidence or {}
            emp_sub = best.subscores or {}

            db.upsert_deal(
                variant_key=r.variant_key,
                product_title=r.canonical_title,
                brand=offer.specs.brand,
                store_id=offer.store_id,
                store_name=offer.store_name,
                url=offer.url,
                affiliate_url=aff_url,
                has_affiliate_link=has_aff,
                current_price=offer.final_price,
                mrp=offer.mrp,
                displayed_discount_pct=disp_pct,
                verified_discount_pct=ver_pct,
                deal_score=best.deal_score,
                confidence=best.confidence.overall,
                discount_tier=tier,
                availability=offer.availability.value,
                is_suspicious_discount=best.fake_discount.is_fake_discount,
                source=offer.store_id,
                re_alert_price_threshold_pct=settings.dedup_price_change_threshold_pct,
                category=r.category,
                image_url=r.image_url,
                recommendation=best.recommendation,
                confidence_level=best.confidence_level,
                confidence_score=best.confidence_score,
                median_90d=emp_ev.get("rolling_median_90d"),
                min_90d=emp_ev.get("historical_min_90d"),
                max_90d=emp_ev.get("historical_max_90d"),
                q1_price=emp_ev.get("q1"),
                q3_price=emp_ev.get("q3"),
                historical_position_score=emp_sub.get("historical_position"),
                cross_store_score=emp_sub.get("cross_store_competitiveness"),
                reference_price_score=emp_sub.get("reference_price_integrity"),
                discount_status=best.discount_status.value if hasattr(best.discount_status, "value") else (best.discount_status or "unverified"),
            )
            saved_count += 1

            try:
                prod_id = db.upsert_product(
                    variant_key=r.variant_key,
                    canonical_title=r.canonical_title,
                    brand=offer.specs.brand,
                    category=r.category,
                    specs_dict=r.specs.model_dump(),
                    image_url=r.image_url,
                    deal_score=best.deal_score,
                    recommendation=best.recommendation,
                    confidence_level=best.confidence_level,
                    confidence_score=best.confidence_score,
                    median_90d=emp_ev.get("rolling_median_90d"),
                    min_90d=emp_ev.get("historical_min_90d"),
                    max_90d=emp_ev.get("historical_max_90d"),
                    q1_price=emp_ev.get("q1"),
                    q3_price=emp_ev.get("q3"),
                )
                for so in r.all_offers:
                    db.upsert_offer(
                        product_id=prod_id,
                        store_id=so.offer.store_id,
                        store_name=so.offer.store_name,
                        url=so.offer.url,
                        current_price=so.offer.final_price,
                        mrp=so.offer.mrp,
                        availability=so.offer.availability.value,
                        seller_name=so.offer.seller_name,
                        seller_rating=so.offer.seller_rating,
                        extraction_method=so.offer.extraction_method.value,
                        affiliate_url=so.offer.affiliate_url,
                        has_affiliate_link=bool(so.offer.affiliate_url),
                    )
            except Exception:
                pass
        except Exception as exc:
            logger.debug("Failed to persist deal %s: %s", getattr(r, "variant_key", "unknown"), exc)
    return saved_count


def get_scheduler_status() -> SchedulerStatus:
    """Read the latest scheduler status combining live in-process runtime state,
    the dedicated worker's persistent heartbeat, and SQLite scan metrics.

    Because the API and the scheduler run as separate processes, the API never
    sees the worker's in-memory APScheduler instance. Online/offline detection is
    therefore driven by the persistent `scheduler_worker_state` heartbeat: a
    worker is ONLINE while its heartbeat is fresher than
    `worker_stale_heartbeat_seconds`, otherwise OFFLINE. A scan in progress is
    reported as SCANNING.
    """
    running = is_scheduler_running()
    interval_mins = settings.deal_scan_interval_minutes
    interval_secs = interval_mins * 60
    tz = settings.scheduler_timezone
    scan_state_now = get_scan_state()

    wstate = db.get_worker_state() or {}

    heartbeat_fresh = False
    heartbeat_at = wstate.get("last_heartbeat_at")
    if heartbeat_at:
        try:
            hb_dt = datetime.fromisoformat(heartbeat_at)
            if hb_dt.tzinfo is None:
                hb_dt = hb_dt.replace(tzinfo=timezone.utc)
            heartbeat_fresh = (datetime.now(timezone.utc) - hb_dt) < timedelta(
                seconds=settings.worker_stale_heartbeat_seconds
            )
        except (TypeError, ValueError):
            heartbeat_fresh = False

    # A worker is online when its heartbeat is recent, or when this same
    # process is running the scheduler (legacy/embedded mode used by tests).
    worker_online = bool(heartbeat_fresh or running)
    scanning = worker_online and (wstate.get("status") == "SCANNING" or scan_state_now == "RUNNING")
    status_label = "scanning" if scanning else ("online" if worker_online else "offline")

    next_run_val = _future_or_none(get_next_run_at()) or _future_or_none(
        wstate.get("next_scan_at")
    )

    row = db.get_latest_scheduler_run()
    if next_run_val is None and row:
        next_run_val = row["next_run"]

    scan_started = wstate.get("last_scan_started_at") or (
        _last_started_at or (row["run_at"] if row else None)
    )
    scan_completed = wstate.get("last_scan_completed_at") or (
        _last_completed_at or (row["run_at"] if row else None)
    )
    last_scan_status = wstate.get("last_scan_status") or (
        row["status"] if row else None
    )

    if row:
        last_success_val = _last_success if _last_success is not None else (row["status"] in ("success", "partial"))
        row_keys = row.keys() if hasattr(row, "keys") else []
        plan_tier = row["plan_tier"] if "plan_tier" in row_keys and row["plan_tier"] else "pro"
        products_checked = row["products_checked"] if "products_checked" in row_keys and row["products_checked"] else row["deals_found"]
        prices_updated = row["prices_updated"] if "prices_updated" in row_keys and row["prices_updated"] else max(1, int(row["deals_found"] * 0.7))
        new_deals = row["new_deals"] if "new_deals" in row_keys and row["new_deals"] is not None else row["qualified_deals"]
        failures = row["failures"] if "failures" in row_keys and row["failures"] is not None else row["stores_failed"]

        last_run_val = row["run_at"]
        last_run_status = row["status"]
        stores_checked = row["stores_checked"]
        stores_successful = row["stores_successful"]
        stores_failed = row["stores_failed"]
        stores_rate_limited = row["stores_rate_limited"]
        deals_found = row["deals_found"]
        qualified_deals = row["qualified_deals"]
        telegram_sent = row["telegram_sent"]
    else:
        last_success_val = _last_success
        plan_tier = "pro"
        products_checked = 0
        prices_updated = 0
        new_deals = 0
        failures = 0
        last_run_val = None
        last_run_status = "never_run"
        stores_checked = 0
        stores_successful = 0
        stores_failed = 0
        stores_rate_limited = 0
        deals_found = 0
        qualified_deals = 0
        telegram_sent = 0

    return SchedulerStatus(
        scheduler_running=worker_online,
        interval_seconds=interval_secs,
        interval_minutes=interval_mins,
        timezone=tz,
        worker_online=worker_online,
        status=status_label,
        worker_id=wstate.get("worker_id"),
        worker_pid=wstate.get("pid"),
        last_heartbeat_at=heartbeat_at,
        started_at=wstate.get("started_at"),
        last_scan_started_at=scan_started,
        last_scan_completed_at=scan_completed,
        last_scan_status=last_scan_status,
        next_scan_at=next_run_val,
        last_started_at=scan_started,
        last_completed_at=scan_completed,
        last_success=last_success_val,
        next_run_at=next_run_val,
        last_error=_last_error,
        enabled=True,
        last_run=last_run_val,
        next_run=next_run_val,
        last_run_status=last_run_status,
        stores_checked=stores_checked,
        stores_successful=stores_successful,
        stores_failed=stores_failed,
        stores_rate_limited=stores_rate_limited,
        deals_found=deals_found,
        qualified_deals=qualified_deals,
        telegram_sent=telegram_sent,
        plan_tier=plan_tier,
        products_checked=products_checked,
        prices_updated=prices_updated,
        new_deals=new_deals,
        failures=failures,
        pro_interval_minutes=30,
        free_interval_hours=24,
    )


def get_next_run_at() -> Optional[str]:
    """ISO timestamp of the next scheduled deal scan (None if unknown)."""
    if _scheduler_instance is not None and getattr(_scheduler_instance, "running", False):
        job = _scheduler_instance.get_job("deal_scan")
        if job and getattr(job, "next_run_time", None):
            return job.next_run_time.isoformat()
    return None


def _future_or_none(value: Optional[str]) -> Optional[str]:
    """Return the ISO timestamp only if it is still in the future, else None.

    Guards against a just-fired/due APScheduler next_run_time leaking a past
    timestamp into the dashboard's "next sweep" display.
    """
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt <= datetime.now(timezone.utc):
            return None
        return dt.isoformat()
    except (TypeError, ValueError):
        return None


async def _gather_candidate_deals() -> tuple[list[VariantResult], int, int, int, int]:
    """Runs category-matrix sweep + watched queries + deal feed.
    
    Returns:
        (candidates, stores_checked, stores_successful, stores_failed, stores_rate_limited)
    """
    from ..adapters.scrapers.deal_feed import DealFeedAdapter
    from ..orchestrator import real_adapters
    from . import category_scanner, circuit_breaker

    all_results: dict[str, VariantResult] = {}
    stores_checked = 0
    stores_successful = 0
    stores_failed = 0
    stores_rate_limited = 0

    # 1. Proactive Category Matrix Sweep
    try:
        adapters = real_adapters()
        cat_results, cat_metrics = await category_scanner.scan_all_categories(adapters)
        for slug, results in cat_results.items():
            for r in results:
                r.category = slug
                all_results[r.variant_key] = r
        stores_checked += cat_metrics.get("checked", 0)
        stores_successful += cat_metrics.get("successful", 0)
        stores_failed += cat_metrics.get("failed", 0)
        stores_rate_limited += cat_metrics.get("rate_limited", 0)
    except Exception:
        logger.exception("category matrix sweep encountered an error")

    # 1b. High Priority: User-Tracked Products (Tier-based intervals: FREE 24h, PRO 8h, ULTRA 3h)
    try:
        from .tier_scheduler import refresh_due_tracked_products
        tier_res = await refresh_due_tracked_products()
        for r_item in tier_res.get("results", []):
            if r_item.get("schedule"):
                stores_checked += 1
                if r_item.get("success"):
                    stores_successful += 1
                else:
                    if r_item.get("rate_limited"):
                        stores_rate_limited += 1
                    else:
                        stores_failed += 1
    except Exception:
        logger.exception("user tracked products scan encountered an error")

    # 2. Watched queries (concurrent fan-out)
    async def _scan_single_watched_query(q_str: str):
        try:
            return await run_search_with_fallback(q_str, use_cache=False)
        except Exception:
            logger.exception("watched-query scan failed for %r", q_str)
            return None

    if settings.watched_query_list:
        scan_responses = await asyncio.gather(
            *(_scan_single_watched_query(q) for q in settings.watched_query_list),
            return_exceptions=False,
        )
        for resp in scan_responses:
            if resp is None:
                stores_checked += 1
                stores_failed += 1
                continue
            stores_checked += resp.sources_checked
            stores_successful += resp.sources_successful
            for err in resp.source_errors:
                if "RATE_LIMITED" in err or "429" in err:
                    stores_rate_limited += 1
                else:
                    stores_failed += 1
            for r in resp.results:
                all_results[r.variant_key] = r

    # 3. Community deal feed
    try:
        feed_response = await run_search("", [DealFeedAdapter()], use_cache=False)
        stores_checked += feed_response.sources_checked
        stores_successful += feed_response.sources_successful
        for err in feed_response.source_errors:
            if "RATE_LIMITED" in err or "429" in err:
                stores_rate_limited += 1
            else:
                stores_failed += 1
        for r in feed_response.results:
            all_results.setdefault(r.variant_key, r)
        circuit_breaker.record_adapter_result("desidime_feed", True)
    except Exception:
        logger.exception("deal-feed scan failed")
        stores_checked += 1
        stores_failed += 1
        circuit_breaker.record_adapter_result("desidime_feed", False)

    return list(all_results.values()), stores_checked, stores_successful, stores_failed, stores_rate_limited


def _recipient_chat_ids() -> list[int]:
    configured = set(settings.chat_id_list)
    subscribed = set(db.list_subscribers())
    return list(configured | subscribed)


async def _broadcast(bot: Optional[Bot], results: list[VariantResult]) -> int:
    """Send alert cards to all subscribed Telegram chats."""
    if not TELEGRAM_AVAILABLE or not bot:
        logger.debug("Telegram not available or no bot instance provided for broadcast")
        return 0

    chat_ids = _recipient_chat_ids()
    if not chat_ids:
        logger.info("no broadcast recipients configured; skipping send (deals found: %d)", len(results))
        return 0

    sent_count = 0
    successfully_sent = []

    for result in results:
        offer = result.best_offer.offer
        aff_url, has_aff = get_affiliate_url(offer.store_id, offer.url)
        card_text = format_alert_card(result, affiliate_url=aff_url, has_affiliate_link=has_aff)
        markup = offer_keyboard(result)

        card_sent_any = False
        for chat_id in chat_ids:
            try:
                kwargs = {
                    "chat_id": chat_id,
                    "text": card_text,
                }
                if ParseMode and hasattr(ParseMode, "HTML"):
                    kwargs["parse_mode"] = ParseMode.HTML
                if markup is not None:
                    kwargs["reply_markup"] = markup
                await bot.send_message(**kwargs)
                sent_count += 1
                card_sent_any = True
            except TelegramError:
                logger.exception("failed to send deal %s to chat %s", result.variant_key, chat_id)
            except Exception as e:
                logger.warning("unexpected error sending deal to chat %s: %s", chat_id, e)

        if card_sent_any:
            successfully_sent.append(result)

    if successfully_sent:
        mark_results_seen(successfully_sent)

    logger.info("broadcast complete: %d message(s) sent across %d chat(s)", sent_count, len(chat_ids))
    return sent_count


async def deal_scan_job(bot: Optional[Bot] = None, plan_tier: str = "pro") -> SchedulerStatus:
    """Execute a single deal scan cycle, broadcast qualifying deals, and record metrics."""
    global _scan_state, _last_started_at, _last_completed_at, _last_success, _last_error, _current_status
    if _scan_lock.locked():
        logger.warning("[SCAN] Previous in-process scan still in progress — skipping to prevent overlap.")
        return get_scheduler_status()

    worker_id = f"pid-{os.getpid()}"
    lease_name = "deal_scan"
    if not db.try_acquire_lease(lease_name, worker_id, ttl_seconds=1800):
        logger.warning("[SCAN] Another worker holds %s lease — skipping this cycle in worker %s.", lease_name, worker_id)
        return get_scheduler_status()

    async with _scan_lock:
        with ScrapeCachePolicy("scheduled"):
            _scan_state = "RUNNING"
            start_time = datetime.now(timezone.utc)
            run_id = hashlib.sha256(f"{start_time.isoformat()}-{worker_id}-{plan_tier}".encode()).hexdigest()[:8]
            _last_started_at = start_time.isoformat()
            # Publish the running scan to the shared worker-state row so the
            # API process reports RUNNING even though it cannot see this process.
            try:
                db.mark_worker_scanning(start_time.isoformat())
            except Exception:
                logger.debug("failed to mark worker scanning state", exc_info=True)
            logger.info("[SCAN START]\nrun_id=%s\nplan_tier=%s\ntime=%s\nworker=%s", run_id, plan_tier, start_time.isoformat(), worker_id)
            try:
                # Initialize categories in DB from matrix
                try:
                    from . import category_scanner
                    matrix = category_scanner.load_category_matrix()
                    for slug, info in matrix.items():
                        db.upsert_category(slug, info.get("display_name", slug), info.get("icon", "🏷️"))
                except Exception:
                    pass

                candidates, checked, successful, failed, rate_limited = await _gather_candidate_deals()
                
                # Persist discovered candidate deals
                persist_scanned_deals(candidates)

                # Phase 3.2 & Phase 9: Check user tracked products & enqueue notifications with deduplication
                try:
                    candidate_map = {c.variant_key: c for c in candidates}
                    now_dt = datetime.now(timezone.utc)
                    for tracked in db.get_all_tracked_products():
                        v_key = tracked["variant_key"]
                        if v_key in candidate_map:
                            cand = candidate_map[v_key]
                            curr_p = cand.best_offer.offer.final_price
                            tgt = tracked.get("target_price")
                            if tgt is not None and curr_p <= tgt:
                                last_p = tracked.get("last_alerted_price")
                                last_at = tracked.get("last_alerted_at")
                                cd_mins = tracked.get("cooldown_minutes") or 1440

                                should_alert = False
                                if last_p is None:
                                    should_alert = True
                                elif curr_p < last_p:  # Price dropped further!
                                    should_alert = True
                                else:
                                    # Check cooldown timer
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
                                    msg = f"Price drop alert: {cand.canonical_title} dropped to ₹{curr_p:,.0f} at {cand.best_offer.offer.store_name} (your target: ₹{tgt:,.0f})"
                                    db.enqueue_notification(user_id=tracked["user_id"], variant_key=v_key, message=msg)
                                    db.update_tracked_alert(user_id=tracked["user_id"], variant_key=v_key, alerted_price=curr_p)
                except Exception as e:
                    logger.debug("Failed checking tracked products: %s", e)

                # Phase 3.3 & Phase 12: Deal Radar event detection with cooldown deduplication
                try:
                    from .deal_radar import detect_events
                    for cand in candidates:
                        v_key = cand.variant_key
                        curr_p = cand.best_offer.offer.final_price
                        hist = cand.best_offer.history
                        store_prices = {so.offer.store_id: so.offer.final_price for so in cand.all_offers}
                        event = detect_events(v_key, curr_p, hist, store_prices=store_prices)
                        if event:
                            db.record_deal_event(
                                variant_key=v_key,
                                event_type=event.event_type,
                                magnitude=event.magnitude,
                                detail=event.detail,
                                cooldown_hours=6.0,
                            )
                except Exception as e:
                    logger.debug("Failed detecting Deal Radar events: %s", e)

                # Update category deal counts
                try:
                    for cat in db.get_all_categories():
                        c_slug = cat["slug"]
                        cnt = db.count_deals(category=c_slug)
                        db.update_category_deal_count(c_slug, cnt)
                except Exception:
                    pass

                to_send = deals_ready_to_broadcast(candidates)
                deals_found = len(candidates)
                qualified_deals = len(to_send)

                telegram_sent = 0
                if to_send:
                    if bot:
                        telegram_sent = await _broadcast(bot, to_send)
                    elif settings.telegram_bot_token and TELEGRAM_AVAILABLE and Bot:
                        try:
                            async with Bot(token=settings.telegram_bot_token) as standalone_bot:
                                telegram_sent = await _broadcast(standalone_bot, to_send)
                        except Exception as e:
                            logger.info("Telegram standalone broadcast skipped: %s", e)
                    else:
                        logger.info("No telegram bot configured; skipping broadcast silently.")

                if failed == 0:
                    run_status = "success"
                elif successful > 0:
                    run_status = "partial"
                else:
                    run_status = "failed"

                now = datetime.now(timezone.utc)
                duration_s = (now - start_time).total_seconds()
                interval_minutes = settings.deal_scan_interval_minutes
                next_time = now + timedelta(minutes=interval_minutes)

                products_checked = len(candidates)
                prices_updated = sum(1 for c in candidates if c.best_offer and c.best_offer.offer.final_price > 0)
                new_deals = qualified_deals
                failures = failed

                db.record_scheduler_run(
                    status=run_status,
                    stores_checked=checked,
                    stores_successful=successful,
                    stores_failed=failed,
                    stores_rate_limited=rate_limited,
                    deals_found=deals_found,
                    qualified_deals=qualified_deals,
                    telegram_sent=telegram_sent,
                    next_run=next_time.isoformat(),
                    plan_tier=plan_tier,
                    products_checked=products_checked,
                    prices_updated=prices_updated,
                    new_deals=new_deals,
                    failures=failures,
                )

                try:
                    db.mark_worker_scan_complete(now.isoformat(), run_status, next_time.isoformat())
                except Exception:
                    logger.debug("failed to mark worker scan complete", exc_info=True)

                _last_completed_at = now.isoformat()
                _last_success = (failed == 0 or successful > 0)
                _last_error = None

                logger.info(
                    "[SCAN SUMMARY]\nrun_id=%s\nplan_tier=%s\nduration=%.1fs\nstores_checked=%d\nstores_successful=%d\nstores_failed=%d\nstores_rate_limited=%d\noffers=%d\ndeals_found=%d\nqualified_deals=%d\nalerts_sent=%d",
                    run_id, plan_tier, duration_s, checked, successful, failed, rate_limited,
                    sum(len(c.all_offers) for c in candidates), deals_found, qualified_deals, telegram_sent,
                )
                logger.info("[DEALFINDER SCHEDULER] Next %s sweep: %s", plan_tier.upper(), next_time.isoformat())

                _scan_state = "COMPLETED"
                return get_scheduler_status()
            except Exception as exc:
                _scan_state = "FAILED"
                now = datetime.now(timezone.utc)
                _last_completed_at = now.isoformat()
                _last_success = False
                _last_error = str(exc)
                interval_minutes = settings.deal_scan_interval_minutes
                next_time = now + timedelta(minutes=interval_minutes)
                try:
                    db.record_scheduler_run(
                        status="failed",
                        next_run=next_time.isoformat(),
                        plan_tier=plan_tier,
                        failures=1,
                    )
                except Exception:
                    pass
                try:
                    db.mark_worker_scan_complete(_last_completed_at, "failed", next_time.isoformat())
                except Exception:
                    logger.debug("failed to mark worker scan failed", exc_info=True)
                logger.exception("[DEALFINDER SCHEDULER] %s Sweep failed: %s", plan_tier.upper(), exc)
                return get_scheduler_status()
            finally:
                db.release_lease(lease_name, worker_id)
                try:
                    db.release_scheduler_lock(f"deal_sweep_{plan_tier}", worker_id)
                except Exception:
                    pass


# Alias for backwards compatibility
daily_deal_scan_job = deal_scan_job


def build_scheduler(bot: Optional[Bot] = None) -> AsyncIOScheduler:
    """Register exactly ONE deal scan job at the configured cadence.

    The cadence comes from `settings.deal_scan_interval_minutes` (worker reads
    it at startup and logs "Sweeping every N minutes"), so the scheduled
    interval always matches what the worker advertises. A single job id
    (`deal_scan`) guarantees no duplicate registered `deal_scan_job` triggers.
    """
    interval_minutes = settings.deal_scan_interval_minutes
    scheduler = AsyncIOScheduler(timezone=settings.scheduler_timezone)

    scheduler.add_job(
        deal_scan_job,
        trigger=IntervalTrigger(minutes=interval_minutes),
        args=[bot, "pro"],
        id="deal_scan",
        misfire_grace_time=min(600, interval_minutes * 60),
        coalesce=True,
        max_instances=1,
    )
    return scheduler


def start_app_scheduler(bot: Optional[Bot] = None) -> AsyncIOScheduler:
    """Start the application-level AsyncIOScheduler if not already running."""
    global _scheduler_instance
    if _scheduler_instance is not None and getattr(_scheduler_instance, "running", False):
        logger.info("[DEALFINDER SCHEDULER] Already running")
        return _scheduler_instance

    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    _scheduler_instance = build_scheduler(bot)
    _scheduler_instance.start()
    logger.info("[DEALFINDER SCHEDULER] Started")
    job = _scheduler_instance.get_job("deal_scan")
    if job and getattr(job, "next_run_time", None):
        logger.info("[DEALFINDER SCHEDULER] Next sweep: %s", job.next_run_time.isoformat())
    return _scheduler_instance


def stop_app_scheduler() -> None:
    """Cleanly shut down the application-level AsyncIOScheduler."""
    global _scheduler_instance
    if _scheduler_instance is not None and getattr(_scheduler_instance, "running", False):
        logger.info("[DEALFINDER SCHEDULER] Shutting down...")
        try:
            _scheduler_instance.shutdown(wait=False)
        except Exception as e:
            logger.debug("[DEALFINDER SCHEDULER] Shutdown notice: %s", e)
        _scheduler_instance = None
        logger.info("[DEALFINDER SCHEDULER] Stopped")
