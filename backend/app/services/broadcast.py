"""
The decision logic for "should this deal get broadcast to Telegram?",
deliberately split into small pure(ish) functions so the scheduler job
itself can stay a thin wrapper and this logic can be unit-tested without
spinning up APScheduler or a bot.

Two gates, both must pass:
  1. `clears_alert_threshold` — is this actually a strong deal? (score or
     discount threshold, AND never a deal flagged as a misleading/fake
     discount — broadcasting a "70% off!" that our own detector thinks is
     inflated would directly contradict the product's trust requirement.)
  2. `not already seen` — dedup against `deals` (and `seen_deals`) so the same
     deal isn't posted every interval unless there is a meaningful price change.
"""
from __future__ import annotations

import hashlib
from typing import List, Optional

from .. import db
from ..config import settings
from ..models import ScoredOffer, VariantResult
from ..scoring import compute_verified_discount, discount_tier
from .affiliate import get_affiliate_url


def make_deal_key(store_id: str, url: str, price: Optional[float] = None) -> str:
    """Stable identity for 'this specific deal'.

    If price is given, incorporates rounded price for backwards compatibility with
    legacy tests. If price is omitted, generates a stable product-level identity
    keyed on (store_id, url).
    """
    if price is not None:
        raw = f"{store_id}|{url}|{round(price)}"
    else:
        raw = f"{store_id}|{url}"
    return hashlib.sha256(raw.encode()).hexdigest()


def is_meaningful_price_change(
    old_price: float, new_price: float, threshold_pct: float = 3.0
) -> bool:
    """Check if the price change between old and new price exceeds threshold percentage."""
    if old_price <= 0:
        return True
    change_pct = abs(new_price - old_price) / old_price * 100.0
    return change_pct >= threshold_pct


def clears_alert_threshold(scored: ScoredOffer) -> bool:
    if scored.fake_discount.is_fake_discount:
        return False  # never promote a discount our own detector distrusts
    if scored.offer.availability.value != "in_stock":
        return False

    # Never alert on unverified deals without sufficient history
    if not getattr(scored.history, "sufficient", True):
        # Only alert if exceptionally strong empirical buy recommendation
        if scored.deal_score is not None and scored.deal_score >= settings.min_deal_score_for_alert and getattr(scored, "recommendation", None) == "BUY":
            return True
        return False

    discount_pct = scored.fake_discount.advertised_discount_pct or 0.0
    if discount_pct >= settings.min_discount_pct_for_alert:
        return True
    if scored.deal_score is not None and scored.deal_score >= settings.min_deal_score_for_alert:
        return True
    return False


def select_alertable_results(results: List[VariantResult]) -> List[VariantResult]:
    """Filter to variants whose best offer clears the alert bar."""
    return [r for r in results if clears_alert_threshold(r.best_offer)]


def drop_already_seen(results: List[VariantResult]) -> List[VariantResult]:
    """Drop deals that have already been broadcast, unless there is a meaningful price drop."""
    fresh = []
    for r in results:
        offer = r.best_offer.offer
        existing = db.get_deal_by_variant_and_store(r.variant_key, offer.store_id)
        if existing is not None:
            if existing["telegram_sent"]:
                old_price = existing["current_price"]
                # Re-alert only on a meaningful price drop
                if not (
                    old_price > 0
                    and offer.final_price < old_price
                    and is_meaningful_price_change(
                        old_price, offer.final_price, settings.dedup_price_change_threshold_pct
                    )
                ):
                    continue
        else:
            # Fallback check against legacy seen_deals table
            legacy_key = make_deal_key(offer.store_id, offer.url, offer.final_price)
            if db.is_deal_seen(legacy_key):
                continue

        fresh.append(r)
    return fresh


def mark_results_seen(results: List[VariantResult]) -> None:
    """Record deals in both the new `deals` table and the legacy `seen_deals` table."""
    for r in results:
        best = r.best_offer
        offer = best.offer

        # 1. Write legacy seen_deals record
        legacy_key = make_deal_key(offer.store_id, offer.url, offer.final_price)
        db.mark_deal_seen(
            deal_key=legacy_key,
            title=r.canonical_title,
            price=offer.final_price,
            store_name=offer.store_name,
            url=offer.url,
            deal_score=best.deal_score,
            variant_key=r.variant_key,
        )

        # 2. Derive verified discount and tier
        verified_pct, _ = compute_verified_discount(offer.final_price, best.history)
        tier = discount_tier(offer.mrp and round((offer.mrp - offer.final_price) / offer.mrp * 100, 1))

        # 3. Generate affiliate link if available
        aff_url, has_aff = get_affiliate_url(offer.store_id, offer.url)

        # 4. Upsert into deals table and mark sent
        deal_id, _ = db.upsert_deal(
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
            displayed_discount_pct=best.fake_discount.advertised_discount_pct,
            verified_discount_pct=verified_pct,
            deal_score=best.deal_score,
            confidence=best.confidence.overall,
            discount_tier=tier,
            availability=offer.availability.value,
            is_suspicious_discount=best.fake_discount.is_fake_discount,
            source=offer.store_id,
            re_alert_price_threshold_pct=settings.dedup_price_change_threshold_pct,
            category=r.category,
            image_url=r.image_url,
            discount_status=best.discount_status.value if hasattr(best.discount_status, "value") else (best.discount_status or "unverified"),
        )
        db.mark_deal_telegram_sent(deal_id)


def deals_ready_to_broadcast(results: List[VariantResult]) -> List[VariantResult]:
    """The full pipeline: threshold filter -> dedup -> cap.

    Marking as seen happens separately (after a successful send), so a delivery
    failure doesn't silently swallow a deal.
    """
    alertable = select_alertable_results(results)
    fresh = drop_already_seen(alertable)
    fresh.sort(key=lambda r: r.best_offer.deal_score if r.best_offer.deal_score is not None else -1.0, reverse=True)
    return fresh[: settings.max_deals_per_broadcast]
