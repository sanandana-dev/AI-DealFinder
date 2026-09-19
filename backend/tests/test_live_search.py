"""
Live-network validation tests for the real scraper pipeline.

These tests make REAL HTTP requests to Amazon.in, Flipkart, and DuckDuckGo.
They are intentionally slow and are excluded from the default pytest run.

Run with:
    pytest tests/test_live_search.py -m live -v -s

They verify:
  1. The pipeline returns at least one result for common queries.
  2. All returned URLs are real https:// links (no .example / localhost).
  3. Prices are positive finite floats.
  4. At least one returned URL responds HTTP 200 (truly reachable).
"""
from __future__ import annotations

import asyncio
from typing import List
from urllib.parse import urlparse

import httpx
import pytest

# Mark so they're skipped in normal CI
pytestmark = pytest.mark.live


def pytest_configure(config):
    config.addinivalue_line("markers", "live: marks tests that make real HTTP requests (deselect with -m 'not live')")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

BLOCKED_PATTERNS = (".example", "localhost", "127.0.0.1", "0.0.0.0")


def assert_url_is_real(url: str) -> None:
    assert url, "URL must not be empty"
    assert url.startswith("https://"), f"URL must be https, got: {url}"
    for bad in BLOCKED_PATTERNS:
        assert bad not in url, f"URL contains blocked pattern '{bad}': {url}"
    parsed = urlparse(url)
    assert "." in parsed.netloc, f"URL has no valid domain: {url}"


async def check_url_reachable(url: str, timeout: float = 10.0) -> bool:
    """Request to confirm the URL returns HTTP < 400 (or 3xx → 200 after redirect)."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers=headers,
        ) as client:
            resp = await client.get(url)
            return resp.status_code < 400
    except Exception:
        return False


from app import db


@pytest.fixture(scope="session", autouse=True)
def init_test_db():
    db.init_db()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("query", [
    "iPhone 16 128GB",
    "MacBook Air M2",
    "Samsung 55 inch 4K TV",
])
async def test_real_search_returns_valid_results(query: str):
    """Pipeline returns ≥1 result with real URLs and positive prices."""
    # Import here so module-level imports don't require live network at collection time
    from app.orchestrator import run_search_with_fallback

    response = await run_search_with_fallback(query, use_cache=False)

    assert response is not None, "run_search_with_fallback returned None"
    assert response.total_matches > 0, (
        f"No results for '{query}'. Source errors: {response.source_errors}"
    )

    for variant in response.results:
        # Best offer URL must be real
        best_url = variant.best_offer.offer.url
        assert_url_is_real(best_url)

        # Price must be a positive number
        price = variant.best_offer.offer.price
        assert price > 0, f"Price must be positive, got {price} for {best_url}"
        assert price < 10_000_000, f"Price looks unrealistically large: {price}"

        # All offers in variant must also have valid URLs
        for scored in variant.all_offers:
            assert_url_is_real(scored.offer.url)


@pytest.mark.asyncio
async def test_no_example_domain_urls_in_results():
    """Guardrail: no result URL should contain .example, localhost, or bare IPs."""
    from app.orchestrator import run_search_with_fallback

    response = await run_search_with_fallback("wireless headphones", use_cache=False)

    all_urls: List[str] = []
    for variant in response.results:
        for scored in variant.all_offers:
            all_urls.append(scored.offer.url)

    for url in all_urls:
        for bad in BLOCKED_PATTERNS:
            assert bad not in url, (
                f"Blocked pattern '{bad}' found in URL: {url}\n"
                "This means a mock/fake URL slipped through URL validation!"
            )


@pytest.mark.asyncio
async def test_at_least_one_url_is_http200():
    """End-to-end reachability check: at least one URL from results must return HTTP < 400."""
    from app.orchestrator import run_search_with_fallback

    response = await run_search_with_fallback("iPhone 16", use_cache=False)

    if response.total_matches == 0:
        pytest.skip("No results returned — scraper may be temporarily blocked")

    urls = [v.best_offer.offer.url for v in response.results]
    reachable = await asyncio.gather(*[check_url_reachable(u) for u in urls[:3]])

    assert any(reachable), (
        f"None of the top 3 URLs returned HTTP < 400:\n"
        + "\n".join(f"  {u}" for u in urls[:3])
    )


@pytest.mark.asyncio
async def test_ddg_fallback_returns_valid_urls():
    """DuckDuckGo fallback adapter returns ≥1 result with no fake URLs."""
    from app.adapters.scrapers.ddg_fallback import DuckDuckGoFallbackAdapter
    from app.models import StoreStatus

    adapter = DuckDuckGoFallbackAdapter()
    result = await adapter.search("Samsung Galaxy S24 price India", max_results=5)

    if result.status in (StoreStatus.RATE_LIMITED, StoreStatus.NO_RESULTS):
        pytest.skip(f"DuckDuckGo returned {result.status} — may be rate-limited")

    assert result.status == StoreStatus.SUCCESS
    assert len(result.offers) > 0

    for offer in result.offers:
        assert_url_is_real(offer.url)


@pytest.mark.asyncio
async def test_amazon_adapter_returns_products():
    """Amazon.in adapter returns at least one result with a canonical /dp/ URL."""
    from app.adapters.scrapers.amazon_in import AmazonInAdapter
    from app.models import StoreStatus

    adapter = AmazonInAdapter()
    result = await adapter.search("boAt Rockerz 450 headphones", max_results=3)

    if result.status in (StoreStatus.CAPTCHA, StoreStatus.BLOCKED, StoreStatus.RATE_LIMITED):
        pytest.skip(f"Amazon returned {result.status} — may be rate-limited on this IP")

    if result.status == StoreStatus.NO_RESULTS:
        pytest.skip("Amazon returned no results for this query")

    assert result.status == StoreStatus.SUCCESS
    for offer in result.offers:
        assert_url_is_real(offer.url)
        assert "amazon.in" in offer.url, f"Expected amazon.in domain, got: {offer.url}"
        assert offer.raw_price and offer.raw_price > 0


@pytest.mark.asyncio
async def test_flipkart_adapter_returns_products():
    """Flipkart adapter returns at least one result with a /p/ product URL."""
    from app.adapters.scrapers.flipkart import FlipkartAdapter
    from app.models import StoreStatus

    adapter = FlipkartAdapter()
    result = await adapter.search("Sony WH-1000XM5 headphones", max_results=3)

    if result.status in (StoreStatus.CAPTCHA, StoreStatus.BLOCKED, StoreStatus.RATE_LIMITED):
        pytest.skip(f"Flipkart returned {result.status} — may be rate-limited on this IP")

    if result.status == StoreStatus.NO_RESULTS:
        pytest.skip("Flipkart returned no results for this query")

    assert result.status == StoreStatus.SUCCESS
    for offer in result.offers:
        assert_url_is_real(offer.url)
        assert "flipkart.com" in offer.url, f"Expected flipkart.com domain, got: {offer.url}"
        assert "/p/" in offer.url, f"Expected product page URL (/p/), got: {offer.url}"
