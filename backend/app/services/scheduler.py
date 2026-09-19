"""
Interval-based automated deal discovery scan + broadcast, wired with APScheduler's AsyncIOScheduler.

Designed to run inside the bot process (see bot/main.py's post_init hook)
so it shares the running asyncio loop and telegram.Bot instance.

Interval cadence is controlled by `deal_scan_interval_minutes` (default 20 min).
Every cycle records metrics to SQLite (`scheduler_runs` table) so the FastAPI
process can serve GET /api/v1/scheduler/status without cross-process IPC issues.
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

logger = logging.getLogger("dealfinder.scheduler")

# Module-level status cache for quick reads within the same process
_current_status: Optional[SchedulerStatus] = None
_scan_lock = asyncio.Lock()
_scan_state: str = "IDLE"  # IDLE, RUNNING, COMPLETED, FAILED


def get_scan_state() -> str:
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
    """Read the latest scheduler status from SQLite or in-memory fallback."""
    row = db.get_latest_scheduler_run()
    if row:
        return SchedulerStatus(
            enabled=True,
            interval_minutes=settings.deal_scan_interval_minutes,
            last_run=row["run_at"],
            next_run=row["next_run"],
            last_run_status=row["status"],
            stores_checked=row["stores_checked"],
            stores_successful=row["stores_successful"],
            stores_failed=row["stores_failed"],
            stores_rate_limited=row["stores_rate_limited"],
            deals_found=row["deals_found"],
            qualified_deals=row["qualified_deals"],
            telegram_sent=row["telegram_sent"],
        )
    return SchedulerStatus(
        enabled=True,
        interval_minutes=settings.deal_scan_interval_minutes,
        last_run=None,
        next_run=None,
        last_run_status="never_run",
    )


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
        cat_results = await category_scanner.scan_all_categories(adapters)
        for slug, results in cat_results.items():
            for r in results:
                r.category = slug
                all_results[r.variant_key] = r
            stores_checked += len(adapters)
            stores_successful += len(adapters)
    except Exception:
        logger.exception("category matrix sweep encountered an error")

    # 2. Watched queries
    for query in settings.watched_query_list:
        try:
            response = await run_search_with_fallback(query, use_cache=False)
            stores_checked += response.sources_checked
            stores_successful += response.sources_successful
            for err in response.source_errors:
                if "RATE_LIMITED" in err or "429" in err:
                    stores_rate_limited += 1
                else:
                    stores_failed += 1
            for r in response.results:
                all_results[r.variant_key] = r
        except Exception:
            logger.exception("watched-query scan failed for %r", query)
            stores_checked += 1
            stores_failed += 1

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


async def deal_scan_job(bot: Optional[Bot] = None) -> SchedulerStatus:
    """Execute a single deal scan cycle, broadcast qualifying deals, and record metrics."""
    global _scan_state
    if _scan_lock.locked():
        logger.warning("[SCAN] Previous scan still in progress — skipping to prevent overlap.")
        return get_scheduler_status()

    async with _scan_lock:
        _scan_state = "RUNNING"
        start_time = datetime.now(timezone.utc)
        logger.info("[SCAN] Starting deal discovery cycle at %s", start_time.isoformat())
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
            if to_send and bot:
                telegram_sent = await _broadcast(bot, to_send)

            if failed == 0:
                run_status = "success"
            elif successful > 0:
                run_status = "partial"
            else:
                run_status = "failed"

            now = datetime.now(timezone.utc)
            duration_s = (now - start_time).total_seconds()
            next_time = now + timedelta(minutes=settings.deal_scan_interval_minutes)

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
            )

            logger.info(
                "[SCAN] Completed in %.1fs: stores_checked=%d successful=%d failed=%d "
                "rate_limited=%d deals_found=%d qualified_deals=%d telegram_sent=%d",
                duration_s, checked, successful, failed, rate_limited, deals_found, qualified_deals, telegram_sent,
            )

            global _current_status
            _current_status = SchedulerStatus(
                enabled=True,
                interval_minutes=settings.deal_scan_interval_minutes,
                last_run=now.isoformat(),
                next_run=next_time.isoformat(),
                last_run_status=run_status,
                stores_checked=checked,
                stores_successful=successful,
                stores_failed=failed,
                stores_rate_limited=rate_limited,
                deals_found=deals_found,
                qualified_deals=qualified_deals,
                telegram_sent=telegram_sent,
            )
            _scan_state = "COMPLETED"
            return _current_status
        except Exception as exc:
            _scan_state = "FAILED"
            logger.exception("[SCAN] Scan cycle failed: %s", exc)
            raise


# Alias for backwards compatibility
daily_deal_scan_job = deal_scan_job


def build_scheduler(bot: Optional[Bot] = None) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=settings.scheduler_timezone)
    scheduler.add_job(
        deal_scan_job,
        trigger=IntervalTrigger(minutes=settings.deal_scan_interval_minutes),
        args=[bot],
        id="deal_scan",
        misfire_grace_time=max(60, settings.deal_scan_interval_minutes * 30),
        coalesce=True,
        max_instances=1,
    )
    return scheduler
