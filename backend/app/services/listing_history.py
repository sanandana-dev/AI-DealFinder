"""
Phase 7: Same-Listing Price History & Discount Correctness.

- History is strictly per `listing_id` (same store, same listing) and append-only
  one observation per scrape — never cross-store and never per user search.
- Verified discount and fake-discount detection require >= min_distinct_days
  (default 7) AND >= min_observations (default 5). Otherwise reports
  "not enough history yet" and caps verdict at INSUFFICIENT_DATA.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import DealVerdict, HistoryStats, NormalizedOffer, PricePoint
from ..pg_models import PriceObservation
from ..pricing import compute_history_stats
from ..scoring import DealScoreOutput, compute_deal_score_v2


async def get_listing_history_stats(
    session: AsyncSession,
    listing_id: int,
    *,
    min_distinct_days: int = settings.history_min_distinct_days,
    min_points: int = settings.history_min_points,
) -> HistoryStats:
    stmt = (
        select(PriceObservation)
        .where(PriceObservation.listing_id == listing_id, PriceObservation.price > 0)
        .order_by(PriceObservation.observed_at.asc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    points: List[PricePoint] = [
        PricePoint(
            observed_at=r.observed_at if r.observed_at.tzinfo else r.observed_at.replace(tzinfo=timezone.utc),
            price=r.price,
            mrp=r.mrp,
            store_id=str(listing_id),
        )
        for r in rows
    ]
    stats = compute_history_stats(points)
    # Enforce configurable minimum distinct days & observation count strictly
    if stats.observed_days < min_distinct_days or len(points) < min_points:
        return HistoryStats(
            sufficient=False,
            days_of_data=stats.days_of_data,
            observed_days=stats.observed_days,
            observation_days=stats.observed_days,
            span_days=stats.span_days,
            distinct_stores=1 if points else 0,
            trend="insufficient_data",
        )
    return stats


def score_listing_with_history(
    offer: NormalizedOffer,
    history: HistoryStats,
    competitor_prices: Optional[List[float]] = None,
) -> DealScoreOutput:
    if not history.sufficient:
        return DealScoreOutput(
            None,
            DealVerdict.INSUFFICIENT_DATA,
            "not enough history yet",
            None,
        )
    return compute_deal_score_v2(offer, history, competitor_prices=competitor_prices)
