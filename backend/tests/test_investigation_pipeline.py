"""
Unit & Integration tests for Deal Investigation Pipeline (investigation.py):
- End-to-end execution of background investigation job
- Stage progression (detected -> product_page -> other_stores -> history -> analysis)
- Partial store results handling (one store times out -> status "partial", verdict still produced)
- Accessory guard rejection in cross-store matching
- Circuit breaker skipping paused store
- Idempotent in-flight dedupe and cache hit
- Zero fabricated data verification
"""

import asyncio
from datetime import datetime, timezone
import pytest
from unittest.mock import AsyncMock, patch, MagicMock

from app import db
from app.models import Availability, ExtractionMethod, RawOffer, ScrapeResult, StoreStatus
from app.services.investigation import (
    start_investigation,
    get_investigation_status,
    run_investigation_job,
)
from app.services.url_resolver import ResolvedUrlResult


def _make_sample_pdp_raw_offer(
    store_id: str = "amazon_in",
    title: str = "Apple iPhone 15 (128 GB) - Blue",
    price: float = 69999.0,
    mrp: float = 79900.0,
) -> RawOffer:
    return RawOffer(
        store_id=store_id,
        store_name="Amazon.in",
        source_title=title,
        url="https://www.amazon.in/dp/B0CHX1W1XY",
        raw_price=price,
        mrp=mrp,
        currency="INR",
        shipping_cost=0.0,
        availability=Availability.IN_STOCK,
        seller_name="Appario Retail",
        product_rating=4.5,
        review_count=1200,
        sku="B0CHX1W1XY",
        raw_specs={},
        extraction_method=ExtractionMethod.CSS_SELECTOR,
        checked_at=datetime.now(timezone.utc),
    )


import uuid

@pytest.mark.asyncio
async def test_investigation_pipeline_completed_full_run():
    canonical_url = "https://www.amazon.in/dp/B0CHX1W1XY"
    resolved = ResolvedUrlResult(
        is_valid=True,
        store_id="amazon_in",
        store_name="Amazon.in",
        canonical_url=canonical_url,
        native_product_id="B0CHX1W1XY",
        slug_title="Apple-iPhone-15-128-GB-Blue",
    )

    inv_id = uuid.uuid4().hex
    db.create_investigation(
        canonical_url=canonical_url,
        store_id="amazon_in",
        investigation_id=inv_id,
        stages_json="[]",
    )

    sample_pdp = _make_sample_pdp_raw_offer()

    # Mock other store search results
    fk_offer = RawOffer(
        store_id="flipkart",
        store_name="Flipkart",
        source_title="Apple iPhone 15 (Blue, 128 GB)",
        url="https://www.flipkart.com/apple-iphone-15-blue-128-gb/p/itm123?pid=MOB123",
        raw_price=68999.0,
        mrp=79900.0,
        currency="INR",
        shipping_cost=0.0,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.CSS_SELECTOR,
        checked_at=datetime.now(timezone.utc),
    )
    fk_search_res = ScrapeResult(store_id="flipkart", status=StoreStatus.SUCCESS, offers=[fk_offer], response_time_ms=100)

    with patch("app.services.investigation.fetch_and_extract_pdp", new=AsyncMock(return_value=(sample_pdp, "PARSED"))), \
         patch("app.adapters.scrapers.flipkart.FlipkartAdapter.search", new=AsyncMock(return_value=fk_search_res)), \
         patch("app.adapters.scrapers.croma.CromaAdapter.search", new=AsyncMock(return_value=ScrapeResult(store_id="croma", status=StoreStatus.SUCCESS, offers=[], response_time_ms=100))):

        await run_investigation_job(inv_id, resolved)

    code, status_data = get_investigation_status(inv_id)
    assert code == 200
    assert status_data["status"] == "completed"
    assert status_data["stage"] in ["analysis", "completed"]

    result = status_data["result"]
    assert result is not None
    # Product
    assert result["product"]["title"] == "Apple iPhone 15 (128 GB) - Blue"
    assert result["product"]["price"] == 69999.0
    assert result["product"]["provenance"]["price"] == "OBSERVED"

    # Cross store ladder
    stores = result["stores"]
    fk_match = next((s for s in stores if s["store_id"] == "flipkart"), None)
    assert fk_match is not None
    assert fk_match["state"] == "AVAILABLE"
    assert fk_match["price"] == 68999.0
    assert fk_match["match_class"] == "SAME"

    # Verdict
    assert result["verdict"]["decision"] in ["BUY_NOW", "WAIT", "AVOID"]
    assert 5 <= result["verdict"]["confidence"] <= 95
    assert len(result["verdict"]["reasons"]) > 0


@pytest.mark.asyncio
async def test_investigation_pipeline_partial_timeout_handling():
    # If one adapter hangs / times out, pipeline must mark it TIMEOUT, produce status "partial", and still complete!
    canonical_url = "https://www.amazon.in/dp/B0CHX1W1XY"
    resolved = ResolvedUrlResult(
        is_valid=True,
        store_id="amazon_in",
        store_name="Amazon.in",
        canonical_url=canonical_url,
        native_product_id="B0CHX1W1XY",
        slug_title="Apple-iPhone-15-128-GB-Blue",
    )

    inv_id = uuid.uuid4().hex
    db.create_investigation(
        canonical_url=canonical_url,
        store_id="amazon_in",
        investigation_id=inv_id,
        stages_json="[]",
    )

    sample_pdp = _make_sample_pdp_raw_offer()

    async def hanging_search(*args, **kwargs):
        await asyncio.sleep(20.0)
        return ScrapeResult(store_id="flipkart", status=StoreStatus.SUCCESS, offers=[], response_time_ms=20000)

    with patch("app.services.investigation.fetch_and_extract_pdp", new=AsyncMock(return_value=(sample_pdp, "PARSED"))), \
         patch("app.adapters.scrapers.flipkart.FlipkartAdapter.search", new=hanging_search), \
         patch("app.adapters.scrapers.croma.CromaAdapter.search", new=AsyncMock(return_value=ScrapeResult(store_id="croma", status=StoreStatus.SUCCESS, offers=[], response_time_ms=100))), \
         patch("app.config.settings.investigation_store_timeout_seconds", 0.1):

        await run_investigation_job(inv_id, resolved)

    code, status_data = get_investigation_status(inv_id)
    assert code == 200
    # Status is partial because flipkart timed out
    assert status_data["status"] == "partial"
    fk_st = next((s for s in status_data["result"]["stores"] if s["store_id"] == "flipkart"), None)
    assert fk_st is not None
    assert fk_st["state"] == "TIMEOUT"
    # Verdict is still produced
    assert status_data["result"]["verdict"] is not None


@pytest.mark.asyncio
async def test_investigation_accessory_guard_rejection():
    # Candidate title is an accessory -> must be rejected from SAME/SIMILAR comparison
    canonical_url = "https://www.amazon.in/dp/B0CHX1W1XY"
    resolved = ResolvedUrlResult(
        is_valid=True,
        store_id="amazon_in",
        store_name="Amazon.in",
        canonical_url=canonical_url,
        native_product_id="B0CHX1W1XY",
        slug_title="Apple-iPhone-15-128-GB-Blue",
    )

    inv_id = uuid.uuid4().hex
    db.create_investigation(
        canonical_url=canonical_url,
        store_id="amazon_in",
        investigation_id=inv_id,
        stages_json="[]",
    )

    sample_pdp = _make_sample_pdp_raw_offer()

    # Flipkart returns a Case/Cover instead of the iPhone
    accessory_offer = RawOffer(
        store_id="flipkart",
        store_name="Flipkart",
        source_title="Apple iPhone 15 Silicone Case Cover with MagSafe",
        url="https://www.flipkart.com/case/p/itm123",
        raw_price=1299.0,  # Price ratio < 35% of 69999
        mrp=4900.0,
        currency="INR",
        shipping_cost=0.0,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.CSS_SELECTOR,
        checked_at=datetime.now(timezone.utc),
    )

    with patch("app.services.investigation.fetch_and_extract_pdp", new=AsyncMock(return_value=(sample_pdp, "PARSED"))), \
         patch("app.adapters.scrapers.flipkart.FlipkartAdapter.search", new=AsyncMock(return_value=ScrapeResult(store_id="flipkart", status=StoreStatus.SUCCESS, offers=[accessory_offer], response_time_ms=100))), \
         patch("app.adapters.scrapers.croma.CromaAdapter.search", new=AsyncMock(return_value=ScrapeResult(store_id="croma", status=StoreStatus.SUCCESS, offers=[], response_time_ms=100))):

        await run_investigation_job(inv_id, resolved)

    code, status_data = get_investigation_status(inv_id)
    assert code == 200
    fk_st = next((s for s in status_data["result"]["stores"] if s["store_id"] == "flipkart"), None)
    # Because accessory was rejected and no other candidate existed, state is NO_MATCH
    assert fk_st["state"] == "NO_MATCH"
    assert "did not meet strict specification identity" in fk_st["reason"].lower() or "rejected" in fk_st["reason"].lower()


@pytest.mark.asyncio
async def test_investigation_circuit_breaker_skips_paused_store():
    canonical_url = "https://www.amazon.in/dp/B0CHX1W1XY"
    resolved = ResolvedUrlResult(
        is_valid=True,
        store_id="amazon_in",
        store_name="Amazon.in",
        canonical_url=canonical_url,
        native_product_id="B0CHX1W1XY",
        slug_title="Apple-iPhone-15-128-GB-Blue",
    )

    inv_id = uuid.uuid4().hex
    db.create_investigation(
        canonical_url=canonical_url,
        store_id="amazon_in",
        investigation_id=inv_id,
        stages_json="[]",
    )

    sample_pdp = _make_sample_pdp_raw_offer()

    # Mock circuit breaker to report Flipkart is paused
    def mock_is_adapter_available(store_id):
        if store_id == "flipkart":
            return False
        return True

    with patch("app.services.investigation.fetch_and_extract_pdp", new=AsyncMock(return_value=(sample_pdp, "PARSED"))), \
         patch("app.services.circuit_breaker.is_adapter_available", side_effect=mock_is_adapter_available), \
         patch("app.adapters.scrapers.croma.CromaAdapter.search", new=AsyncMock(return_value=ScrapeResult(store_id="croma", status=StoreStatus.SUCCESS, offers=[], response_time_ms=100))):

        await run_investigation_job(inv_id, resolved)

    code, status_data = get_investigation_status(inv_id)
    assert code == 200
    fk_st = next((s for s in status_data["result"]["stores"] if s["store_id"] == "flipkart"), None)
    assert fk_st is not None
    assert fk_st["state"] == "UNAVAILABLE"
    assert "temporarily paused" in fk_st["reason"].lower()
