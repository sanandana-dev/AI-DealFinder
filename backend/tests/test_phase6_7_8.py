from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db_pg import Base
from app.models import Availability, ExtractionMethod, NormalizedOffer, NormalizedSpecs, RawOffer
from app.pg_models import BankOffer, PriceObservation, Product, Store, StoreListing
from app.services.bank_offers import compute_effective_price, expire_stale_bank_offers
from app.services.listing_history import get_listing_history_stats, score_listing_with_history
from app.services.validation_pipeline import validate_and_normalize_offer


def test_phase6_validation_pipeline_rejects_and_sanitizes():
    # 1. Invalid URL / domain mismatch
    bad_url = RawOffer(
        store_id="amazon_in", store_name="Amazon.in", source_title="iPhone 16",
        url="http://amazon.in/dp/1", raw_price=69999, availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
    )
    assert validate_and_normalize_offer(bad_url, evidence_id=1).accepted is False

    wrong_dom = RawOffer(
        store_id="amazon_in", store_name="Amazon.in", source_title="iPhone 16",
        url="https://evil.example/dp/1", raw_price=69999, availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
    )
    assert validate_and_normalize_offer(wrong_dom, expected_domain="amazon.in", evidence_id=1).accepted is False

    # 2. MRP < price -> drops MRP, never invents/fixes price
    bad_mrp = RawOffer(
        store_id="amazon_in", store_name="Amazon.in", source_title="Apple iPhone 16 128GB",
        url="https://www.amazon.in/dp/B001", raw_price=69999, mrp=50000,
        availability=Availability.IN_STOCK, extraction_method=ExtractionMethod.STRUCTURED_DATA,
    )
    dec = validate_and_normalize_offer(bad_mrp, expected_domain="amazon.in", evidence_id=10)
    assert dec.accepted is True
    assert dec.cleaned_mrp is None
    assert dec.specs is not None and dec.specs.storage == "128GB"

    # 3. Accessory rejected when searching smartphones
    acc = RawOffer(
        store_id="amazon_in", store_name="Amazon.in", source_title="iPhone 16 Silicone Case Cover",
        url="https://www.amazon.in/dp/B0CASE", raw_price=499,
        availability=Availability.IN_STOCK, extraction_method=ExtractionMethod.CSS_SELECTOR,
    )
    assert validate_and_normalize_offer(
        acc, expected_domain="amazon.in", evidence_id=11, reject_accessories_for_category="smartphones"
    ).accepted is False

    # 4. Outlier price jump (>45% drop) -> flagged for re-verification
    outlier = RawOffer(
        store_id="amazon_in", store_name="Amazon.in", source_title="Apple iPhone 16 128GB",
        url="https://www.amazon.in/dp/B001", raw_price=20000,
        availability=Availability.IN_STOCK, extraction_method=ExtractionMethod.CSS_SELECTOR,
    )
    out_dec = validate_and_normalize_offer(
        outlier, expected_domain="amazon.in", evidence_id=12, last_observed_price=70000
    )
    assert out_dec.accepted is False
    assert out_dec.needs_reverification is True


@pytest.mark.asyncio
async def test_phase7_same_listing_history_minimum_days(tmp_path: Path):
    db_file = tmp_path / "phase7.sqlite"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime.now(timezone.utc)

    async with factory() as session:
        st = Store(id="amazon_in", name="Amazon.in", base_url="https://www.amazon.in")
        prod = Product(variant_key="v1", canonical_title="Test Phone", normalized_specs={})
        session.add_all([st, prod])
        await session.flush()

        l1 = StoreListing(product_id=prod.id, store_id="amazon_in", product_url="https://www.amazon.in/dp/1", source_title="Test Phone")
        l2 = StoreListing(product_id=prod.id, store_id="amazon_in", product_url="https://www.amazon.in/dp/2", source_title="Other Listing")
        session.add_all([l1, l2])
        await session.flush()

        # Only 3 distinct days on l1 -> insufficient! (even if l2 has 10 days)
        for d in range(3):
            session.add(PriceObservation(listing_id=l1.id, observed_at=now - timedelta(days=d), price=10000.0))
        for d in range(10):
            session.add(PriceObservation(listing_id=l2.id, observed_at=now - timedelta(days=d), price=12000.0))
        await session.commit()

        hist_l1 = await get_listing_history_stats(session, l1.id, min_distinct_days=7, min_points=5)
        assert hist_l1.sufficient is False

        norm_offer = NormalizedOffer(
            offer_id="1", store_id="amazon_in", store_name="Amazon.in", source_title="Test Phone",
            url="https://www.amazon.in/dp/1", price=9000.0, final_price=9000.0, mrp=12000.0,
            availability=Availability.IN_STOCK, extraction_method=ExtractionMethod.STRUCTURED_DATA,
            checked_at=now, specs=NormalizedSpecs(),
        )
        scored = score_listing_with_history(norm_offer, hist_l1)
        assert scored.verdict.value == "INSUFFICIENT_DATA"
        assert "not enough history yet" in scored.explanation

        # Add 5 more distinct days to l1 -> now 8 days -> sufficient!
        for d in range(3, 8):
            session.add(PriceObservation(listing_id=l1.id, observed_at=now - timedelta(days=d), price=11000.0))
        await session.commit()
        hist_l1_full = await get_listing_history_stats(session, l1.id, min_distinct_days=7, min_points=5)
        assert hist_l1_full.sufficient is True

    await engine.dispose()


@pytest.mark.asyncio
async def test_phase8_bank_offers_deterministic_and_expiry(tmp_path: Path):
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    flat_offer = BankOffer(
        store_id="amazon_in", bank="HDFC", card_type="credit", discount_type="percent",
        discount_value=10.0, max_discount_cap=3000.0, min_transaction=20000.0,
        is_deterministic=True, terms_text="10% up to ₹3,000 on HDFC Credit Card",
        valid_to=now + timedelta(days=5), observed_at=now, is_active=True,
    )
    res_ok = compute_effective_price(50000.0, flat_offer, now=now)
    assert res_ok.effective_price == 47000.0
    assert res_ok.saving == 3000.0

    # Below min_transaction
    res_low = compute_effective_price(15000.0, flat_offer, now=now)
    assert res_low.applicable is False
    assert res_low.effective_price is None

    # Non-deterministic cashback/EMI -> no computed effective price
    nondet = BankOffer(
        store_id="flipkart", bank="SBI", card_type="emi", discount_type="no_cost_emi",
        discount_value=0.0, is_deterministic=False, terms_text="No-cost EMI on select tenures",
        observed_at=now, is_active=True,
    )
    res_nondet = compute_effective_price(50000.0, nondet, now=now)
    assert res_nondet.effective_price is None
    assert "Conditional" in res_nondet.conditional_label

    # Auto-expiry in DB
    db_file = tmp_path / "phase8.sqlite"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as session:
        session.add(Store(id="amazon_in", name="Amazon.in", base_url="https://www.amazon.in"))
        session.add(BankOffer(
            store_id="amazon_in", bank="ICICI", card_type="credit", discount_type="flat",
            discount_value=1000.0, is_deterministic=True, terms_text="Expired",
            valid_to=now - timedelta(hours=1), observed_at=now - timedelta(days=1), is_active=True,
        ))
        await session.commit()
        expired_count = await expire_stale_bank_offers(session, now=now)
        assert expired_count == 1
    await engine.dispose()
