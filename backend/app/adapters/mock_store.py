"""
DEPRECATED — kept only for unit-test compatibility.

The production search endpoint (main.py) now uses real_adapters() from
orchestrator.py (Amazon.in, Flipkart, DesiDime deal feed, DuckDuckGo
fallback). MockStoreAdapter is only used by the offline pytest suite
(test_matching, test_scoring, test_api_integration) which validates the
pipeline logic without needing live network access.

DO NOT add this adapter to main.py or any production code path.

A real implementation would replace `_fetch` with:
  1. httpx GET against the store's search endpoint (HTTP-first)
  2. structured-data (JSON-LD) parsing, falling back to CSS selectors
  3. Playwright only if the page is client-side rendered with no JSON-LD

...but would return the exact same ScrapeResult/RawOffer shape, so nothing
above this layer would need to change.
"""
from __future__ import annotations

import asyncio
import random
from datetime import datetime, timedelta, timezone
from typing import List

from ..models import RawOffer, ScrapeResult, StoreStatus
from .base import BaseStoreAdapter
from .mock_catalog import STORES, listings_for_query


class MockStoreAdapter(BaseStoreAdapter):
    def __init__(self, store_id: str, failure_rate: float = 0.0):
        if store_id not in STORES:
            raise ValueError(f"unknown mock store_id: {store_id}")
        self.store_id = store_id
        self.store_name = STORES[store_id]
        self.failure_rate = failure_rate  # lets tests simulate RATE_LIMITED/etc.

    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        await asyncio.sleep(0.01)  # stand-in for network latency

        if self.failure_rate and random.random() < self.failure_rate:
            return ScrapeResult(
                store_id=self.store_id,
                status=StoreStatus.RATE_LIMITED,
                error_message="Simulated 429 from store",
                response_time_ms=10,
            )

        keywords = [t for t in query.lower().split() if len(t) > 1]
        listings = listings_for_query(keywords, self.store_id)[:max_results]

        if not listings:
            return ScrapeResult(store_id=self.store_id, status=StoreStatus.NO_RESULTS, response_time_ms=12)

        now = datetime.now(timezone.utc)
        offers: List[RawOffer] = []
        for listing in listings:
            offers.append(
                RawOffer(
                    store_id=self.store_id,
                    store_name=self.store_name,
                    source_title=listing.title,
                    url=f"https://{self.store_id}.teststore.in/product/{listing.product_key}",
                    raw_price=listing.current_price,
                    mrp=listing.mrp,
                    currency="INR",
                    shipping_cost=0.0,
                    availability=listing.availability,
                    seller_name=listing.seller_name,
                    seller_rating=listing.seller_rating,
                    brand=listing.brand,
                    model=None,
                    sku=None,
                    gtin_ean=listing.gtin_ean,
                    raw_specs=listing.raw_specs,
                    extraction_method=listing.extraction_method,
                    checked_at=now - timedelta(minutes=listing.minutes_ago_checked),
                )
            )

        return ScrapeResult(store_id=self.store_id, status=StoreStatus.SUCCESS, offers=offers, response_time_ms=18)


def all_mock_adapters() -> List[MockStoreAdapter]:
    return [MockStoreAdapter(store_id) for store_id in STORES]
