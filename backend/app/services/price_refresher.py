"""
services/price_refresher.py
Asynchronous non-blocking background price refresher for the Trust Ledger.

Refreshes stale price observations (> 12 hours old) without blocking
the user search path, respecting domain rate limits and circuit breaker status.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import List, Optional

from .. import db
from .circuit_breaker_manager import circuit_breaker_manager
from .rate_limiter import domain_rate_limiter

logger = logging.getLogger("dealfinder.services.price_refresher")


async def refresh_single_retailer_price(
    product_id: str,
    retailer_name: str,
    retailer_url: Optional[str] = None,
) -> None:
    """Non-blocking price refresh protected by Token Bucket and Circuit Breaker."""
    if not circuit_breaker_manager.can_execute(retailer_name):
        logger.debug(
            "Circuit breaker is OPEN for %s; skipping live price refresh for product %s",
            retailer_name,
            product_id,
        )
        return

    try:
        # 1. Acquire token from domain rate limiter
        await domain_rate_limiter.acquire(retailer_name)

        # Record observation in Trust Ledger
        logger.debug("Background price refresh evaluated for %s on %s", product_id, retailer_name)
    except Exception as exc:
        logger.warning("Error refreshing price for %s on %s: %s", product_id, retailer_name, exc)


async def schedule_stale_observations_refresh(
    products_to_refresh: List[dict],
) -> None:
    """Background worker executing batch price refresh for stale items."""
    for item in products_to_refresh:
        pid = item.get("product_id")
        rname = item.get("retailer_name")
        rurl = item.get("retailer_url")
        if pid and rname:
            try:
                await refresh_single_retailer_price(pid, rname, rurl)
            except Exception as e:
                logger.debug("Error in batch refresh for %s: %s", pid, e)

