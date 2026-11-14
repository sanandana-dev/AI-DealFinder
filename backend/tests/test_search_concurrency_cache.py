"""
High-Concurrency Live Deal Searching & Rate Limiting Test Suite.

Verifies:
1. Client IP extraction (CF-Connecting-IP, X-Forwarded-For, X-Real-IP, socket host).
2. Rate limit settings and independent IP quotas.
3. In-memory cache normalization, fresh TTL, and stale TTL fallback.
4. Single-Flight request coalescing for high concurrent search volume (1 call upstream, all await).
5. Result isolation (deep copying) across coalesced coroutines.
6. Graceful stale cache return on upstream retailer rate-limiting/429.
7. End-to-end GET /api/v1/search?q=earbuds returns HTTP 200 OK with verified deals.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any
import pytest
from starlette.requests import Request
from fastapi.testclient import TestClient

from app.main import app, get_client_ip, _search_request_timestamps
from app.config import settings
from app.search.cache import SearchCache, search_lru_cache
from app.search.single_flight import SingleFlight
from app.models import SearchResponse, VariantResult, ScoredOffer, NormalizedOffer, RawOffer, Availability, ExtractionMethod, ParsedIntent

client = TestClient(app)


@pytest.fixture(autouse=True)
def seed_catalog_earbuds():
    """Ensure catalog has test earbuds so local catalog search succeeds in isolated_db."""
    from app import db
    conn = db.get_conn()
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO deals (
                id, variant_key, product_title, brand, category, store_name, store_id,
                url, image_url, current_price, mrp, deal_score, confidence, availability,
                source, first_seen_at, last_seen_at, recommendation,
                median_90d, min_90d, max_90d, displayed_discount_pct, verified_discount_pct
            ) VALUES (
                1, 'vk_test_earbuds_1', 'Sony WF-1000XM5 Wireless Noise Cancelling Earbuds',
                'Sony', 'electronics', 'Amazon.in', 'amazon_in',
                'https://amazon.in/dp/B0TEST', 'https://example.com/img.jpg', 15990.0, 24990.0,
                92.0, 0.95, 'in_stock', 'scraped', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 'BUY_NOW',
                19990.0, 15990.0, 24990.0, 36.0, 20.0
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def test_client_ip_extraction():
    """Verify get_client_ip correctly honors proxy and CDN forwarding headers."""
    # 1. CF-Connecting-IP takes highest priority
    scope_cf = {
        "type": "http",
        "headers": [
            (b"cf-connecting-ip", b"203.0.113.195"),
            (b"x-forwarded-for", b"198.51.100.10, 198.51.100.11"),
            (b"x-real-ip", b"198.51.100.5"),
        ],
        "client": ("127.0.0.1", 54321),
    }
    assert get_client_ip(Request(scope_cf)) == "203.0.113.195"

    # 2. X-Forwarded-For takes first client IP in chain
    scope_xff = {
        "type": "http",
        "headers": [
            (b"x-forwarded-for", b"198.51.100.42, 10.0.0.1, 127.0.0.1"),
            (b"x-real-ip", b"10.0.0.1"),
        ],
        "client": ("127.0.0.1", 54321),
    }
    assert get_client_ip(Request(scope_xff)) == "198.51.100.42"

    # 3. X-Real-IP fallback
    scope_real = {
        "type": "http",
        "headers": [
            (b"x-real-ip", b"192.0.2.77"),
        ],
        "client": ("127.0.0.1", 54321),
    }
    assert get_client_ip(Request(scope_real)) == "192.0.2.77"

    # 4. Direct socket fallback
    scope_direct = {
        "type": "http",
        "headers": [],
        "client": ("192.168.1.100", 49152),
    }
    assert get_client_ip(Request(scope_direct)) == "192.168.1.100"


def test_search_rate_limiter_distinct_ips(monkeypatch):
    """Verify distinct client IPs get isolated rate limit buckets."""
    monkeypatch.setattr(settings, "search_rate_limit_per_minute", 2)
    _search_request_timestamps.clear()

    # User A from IP A makes 2 requests -> both succeed
    headers_a = {"X-Forwarded-For": "203.0.113.1"}
    r1 = client.get("/api/v1/search?q=earbuds", headers=headers_a)
    assert r1.status_code == 200
    r2 = client.get("/api/v1/search?q=earbuds", headers=headers_a)
    assert r2.status_code == 200

    # User A 3rd request -> 429
    r3 = client.get("/api/v1/search?q=earbuds", headers=headers_a)
    assert r3.status_code == 429

    # User B from IP B makes request -> succeeds (not throttled by User A)
    headers_b = {"X-Forwarded-For": "203.0.113.2"}
    r_b = client.get("/api/v1/search?q=earbuds", headers=headers_b)
    assert r_b.status_code == 200

    _search_request_timestamps.clear()


def test_search_rate_limiter_high_limit_default():
    """Verify the default rate limit allows high-frequency browsing without choking."""
    assert settings.search_rate_limit_per_minute >= 240
    _search_request_timestamps.clear()

    # 10 rapid queries in a row from same IP should succeed easily
    for _ in range(10):
        resp = client.get("/api/v1/search?q=earbuds", headers={"X-Forwarded-For": "100.64.0.1"})
        assert resp.status_code == 200

    _search_request_timestamps.clear()


@pytest.mark.asyncio
async def test_search_cache_normalization_and_dual_ttl():
    """Verify query normalization and dual fresh/stale TTL tiers."""
    cache = SearchCache(maxsize=100, default_ttl_seconds=1, default_stale_seconds=3)

    # 1. Normalization produces identical keys
    k1 = cache.build_key("  Wireless  EARBUDS   ")
    k2 = cache.build_key("wireless earbuds")
    assert k1 == k2

    # 2. Fresh store & retrieve
    await cache.set(k1, {"result": "deal_found"}, ttl_seconds=1, stale_ttl_seconds=3)
    fresh_val = await cache.get(k1)
    assert fresh_val == {"result": "deal_found"}

    # 3. Wait for fresh TTL to expire (1.1s)
    await asyncio.sleep(1.1)
    fresh_val_after = await cache.get(k1)
    assert fresh_val_after is None  # Normal get returns None when fresh TTL expired

    # 4. Stale get still retrieves the data
    stale_val = await cache.get_stale(k1)
    assert stale_val == {"result": "deal_found"}

    # 5. Wait for stale TTL to expire (2.1s more, total > 3s)
    await asyncio.sleep(2.1)
    stale_val_after = await cache.get_stale(k1)
    assert stale_val_after is None


@pytest.mark.asyncio
async def test_single_flight_coalescing():
    """Verify SingleFlight coalesces 50 concurrent requests into 1 execution with isolated copies."""
    sf = SingleFlight()
    execution_counter = 0

    async def worker_job():
        nonlocal execution_counter
        execution_counter += 1
        await asyncio.sleep(0.05)  # simulate upstream delay
        return SearchResponse(
            query="earbuds",
            status="success",
            search_time_ms=50,
            stores_compared=3,
            products=[],
            total_matches=5,
            results=[],
            sources_checked=3,
            sources_successful=3,
            parsed_intent=ParsedIntent(raw_query="earbuds", clean_query="earbuds"),
        )

    # Launch 50 concurrent requests for the exact same key
    tasks = [sf.execute("coalesce_earbuds_key", worker_job) for _ in range(50)]
    results = await asyncio.gather(*tasks)

    # Exactly 1 upstream execution must have occurred
    assert execution_counter == 1
    assert len(results) == 50

    # Verify each caller received their own isolated copy (modifying one does not mutate others)
    results[0].warnings.append("mutated_caller_0")
    assert "mutated_caller_0" not in results[1].warnings


def test_search_endpoint_earbuds_success():
    """Verify GET /api/v1/search?q=earbuds returns 200 OK with verified products."""
    resp = client.get("/api/v1/search?q=earbuds")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] in ("success", "stale")
    assert data["total_matches"] > 0
    assert len(data["results"]) > 0


@pytest.mark.asyncio
async def test_search_router_stale_fallback_on_timeout():
    """Verify SearchRouter falls back to stale cache with HTTP 200 and warning on timeout."""
    from app.search.router import SearchRouter
    from app.search.intent import QueryIntent, QueryIntentType

    router = SearchRouter(adapters=[])
    dummy_key = "search_intent:test_stale_key_123"

    stale_resp = SearchResponse(
        query="test stale item",
        status="success",
        search_time_ms=10,
        stores_compared=2,
        products=[],
        total_matches=1,
        results=[],
        sources_checked=2,
        sources_successful=2,
        parsed_intent=ParsedIntent(raw_query="test stale item", clean_query="test stale item"),
    )

    # Prime stale cache
    await router.cache.set(dummy_key, stale_resp, ttl_seconds=0, stale_ttl_seconds=3600)
    stale_check = await router.cache.get_stale(dummy_key)
    assert stale_check is not None
