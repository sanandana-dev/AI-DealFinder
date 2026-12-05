from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.main as main_module
from app.db_pg import Base
from app.models import NormalizedSpecs
from app.pg_models import PriceObservation, Product, Store, StoreListing
from app.search.db_search import (
    DbSearchService,
    DiscoveryCoordinator,
    check_listing_merge_candidate,
    normalize_query_hash,
)


async def _seed_catalog(session: AsyncSession) -> None:
    now = datetime.now(timezone.utc)
    stores = [
        Store(id="amazon_in", name="Amazon.in", tier=1, source_type="api", base_url="https://www.amazon.in"),
        Store(id="flipkart", name="Flipkart", tier=1, source_type="api", base_url="https://www.flipkart.com"),
        Store(id="croma", name="Croma", tier=2, source_type="http", base_url="https://www.croma.com"),
    ]
    session.add_all(stores)

    catalog_items = [
        ("iphone-16-128gb", "Apple", "iPhone 16", "smartphones", "Apple iPhone 16 (128GB) - Black", {"storage": "128GB", "ram": "8GB"}, "B0IPH16128", 69999.0),
        ("iphone-16-256gb", "Apple", "iPhone 16", "smartphones", "Apple iPhone 16 (256GB) - Black", {"storage": "256GB", "ram": "8GB"}, "B0IPH16256", 79999.0),
        ("iphone-16-case", "Generic", "Silicone Case", "accessories", "iPhone 16 Silicone Case Back Cover", {}, "B0CASE16", 499.0),
        ("iphone-15-128gb", "Apple", "iPhone 15", "smartphones", "Apple iPhone 15 (128GB) - Blue", {"storage": "128GB"}, "B0IPH15128", 59999.0),
        ("galaxy-s24-256gb", "Samsung", "Galaxy S24", "smartphones", "Samsung Galaxy S24 5G (256GB)", {"storage": "256GB", "ram": "8GB"}, "B0S24256", 64999.0),
        ("oneplus-12-256gb", "OnePlus", "OnePlus 12", "smartphones", "OnePlus 12 5G (12GB RAM, 256GB)", {"storage": "256GB", "ram": "12GB"}, "B0OP12", 57999.0),
        ("asus-tuf-4050", "ASUS", "TUF Gaming F15", "laptops", "ASUS TUF Gaming F15 RTX 4050 16GB RAM 512GB SSD", {"gpu": "RTX 4050", "ram": "16GB", "storage": "512GB"}, "B0TUF4050", 72990.0),
        ("asus-tuf-4060", "ASUS", "TUF Gaming F15", "laptops", "ASUS TUF Gaming F15 RTX 4060 16GB RAM 1TB SSD", {"gpu": "RTX 4060", "ram": "16GB", "storage": "1TB"}, "B0TUF4060", 92990.0),
        ("hp-victus-4050", "HP", "Victus 16", "laptops", "HP Victus Gaming Laptop RTX 4050 16GB RAM", {"gpu": "RTX 4050", "ram": "16GB"}, "B0VIC4050", 67990.0),
        ("macbook-air-m3", "Apple", "MacBook Air M3", "laptops", "Apple MacBook Air M3 8GB RAM 256GB SSD", {"ram": "8GB", "storage": "256GB", "cpu": "M3"}, "B0MBAIRM3", 99900.0),
        ("sony-xm5", "Sony", "WH-1000XM5", "audio", "Sony WH-1000XM5 Wireless Noise Cancelling Headphones", {}, "B0SONYXM5", 26990.0),
        ("boat-rockerz-450", "boAt", "Rockerz 450", "audio", "boAt Rockerz 450 Bluetooth Headphones", {}, "B0BOAT450", 1499.0),
        ("jbl-tune-770nc", "JBL", "Tune 770NC", "audio", "JBL Tune 770NC Wireless Headphones", {}, "B0JBL770", 5499.0),
        ("samsung-55-4k-tv", "Samsung", "Crystal 4K UHD 55", "tvs", "Samsung 55 inch Crystal 4K UHD Smart TV", {"screen_size": '55"'}, "B0SAM55TV", 43990.0),
        ("lg-oled-55", "LG", "OLED C3 55", "tvs", "LG 55 inch 4K OLED Smart TV", {"screen_size": '55"'}, "B0LG55C3", 114990.0),
        ("nike-pegasus-40", "Nike", "Air Zoom Pegasus 40", "shoes", "Nike Air Zoom Pegasus 40 Running Shoes", {}, "B0NIKEP40", 7995.0),
        ("ipad-air-m2", "Apple", "iPad Air M2", "tablets", "Apple iPad Air M2 128GB Wi-Fi", {"storage": "128GB", "cpu": "M2"}, "B0IPADM2", 54900.0),
        ("kindle-paperwhite", "Kindle", "Kindle Paperwhite", "tablets", "Amazon Kindle Paperwhite 16GB", {"storage": "16GB"}, "B0KINDLE16", 14999.0),
    ]

    for vkey, brand, model, cat, title, specs, sku, price in catalog_items:
        p = Product(
            variant_key=vkey,
            brand=brand,
            model=model,
            category=cat,
            canonical_title=title,
            normalized_specs=specs,
            gtin_ean=sku,
        )
        session.add(p)
        await session.flush()

        listing = StoreListing(
            product_id=p.id,
            store_id="amazon_in",
            product_url=f"https://www.amazon.in/dp/{sku}",
            store_sku=sku,
            source_title=title,
            seller_name="Appario Retail",
        )
        session.add(listing)
        await session.flush()

        session.add(
            PriceObservation(
                listing_id=listing.id,
                observed_at=now - timedelta(minutes=5),
                price=price,
                mrp=price + 5000.0,
                availability="in_stock",
                extraction_method="structured_data",
                source_tier=1,
            )
        )
    await session.commit()


@pytest.mark.asyncio
async def test_40_query_labelled_relevance_and_hard_filters(tmp_path: Path):
    db_file = tmp_path / "phase3_rel.sqlite"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as session:
        await _seed_catalog(session)
        svc = DbSearchService()

        # 40-query labelled relevance set: (query, expected_top_variant_key)
        labelled_queries = [
            ("iPhone 16 128GB", "iphone-16-128gb"),
            ("iPhone 16 256GB", "iphone-16-256gb"),
            ("Apple iPhone 16", "iphone-16-128gb"),
            ("iPhone 15 128GB", "iphone-15-128gb"),
            ("Samsung Galaxy S24", "galaxy-s24-256gb"),
            ("Galaxy S24 256GB", "galaxy-s24-256gb"),
            ("OnePlus 12 12GB RAM", "oneplus-12-256gb"),
            ("OnePlus 12 256GB", "oneplus-12-256gb"),
            ("ASUS TUF RTX 4050", "asus-tuf-4050"),
            ("ASUS TUF RTX 4060", "asus-tuf-4060"),
            ("HP Victus RTX 4050", "hp-victus-4050"),
            ("gaming laptop RTX 4050 under 70k", "hp-victus-4050"),
            ("MacBook Air M3", "macbook-air-m3"),
            ("Apple MacBook Air 256GB", "macbook-air-m3"),
            ("Sony WH-1000XM5", "sony-xm5"),
            ("Sony noise cancelling headphones", "sony-xm5"),
            ("boAt Rockerz 450", "boat-rockerz-450"),
            ("boAt headphones under 2000", "boat-rockerz-450"),
            ("JBL Tune 770NC", "jbl-tune-770nc"),
            ("Samsung 55 inch 4K TV", "samsung-55-4k-tv"),
            ("LG OLED 55 TV", "lg-oled-55"),
            ("Nike Pegasus 40", "nike-pegasus-40"),
            ("iPad Air M2", "ipad-air-m2"),
            ("Kindle Paperwhite", "kindle-paperwhite"),
            ("B0IPH16128", "iphone-16-128gb"),
            ("B0IPH16256", "iphone-16-256gb"),
            ("B0TUF4050", "asus-tuf-4050"),
            ("B0TUF4060", "asus-tuf-4060"),
            ("B0SONYXM5", "sony-xm5"),
            ("B0BOAT450", "boat-rockerz-450"),
            ("B0JBL770", "jbl-tune-770nc"),
            ("B0SAM55TV", "samsung-55-4k-tv"),
            ("B0LG55C3", "lg-oled-55"),
            ("B0NIKEP40", "nike-pegasus-40"),
            ("B0IPADM2", "ipad-air-m2"),
            ("B0KINDLE16", "kindle-paperwhite"),
            ("Samsung 4K TV under 50k", "samsung-55-4k-tv"),
            ("iPhone 16 under 75000", "iphone-16-128gb"),
            ("gaming laptop under 75k", "hp-victus-4050"),
            ("JBL wireless headphones under 6000", "jbl-tune-770nc"),
        ]
        assert len(labelled_queries) == 40

        for query, expected_vkey in labelled_queries:
            resp, _, freshness = await svc.search(session, query)
            assert resp.total_matches >= 1, f"No matches for '{query}'"
            assert resp.results[0].variant_key == expected_vkey, (
                f"Query '{query}' ranked '{resp.results[0].variant_key}' instead of '{expected_vkey}'"
            )
            assert freshness == "fresh"
            assert resp.results[0].best_offer.offer.checked_at is not None

        # Verify silicone case is excluded when searching for iPhone 16 phone
        iphone_resp, _, _ = await svc.search(session, "iPhone 16")
        returned_keys = [r.variant_key for r in iphone_resp.results]
        assert "iphone-16-case" not in returned_keys

    await engine.dispose()


@pytest.mark.asyncio
async def test_discovery_coalescing_negative_cache_and_polling_endpoint(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "phase3_disc.sqlite"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    coord = DiscoveryCoordinator()
    svc = DbSearchService(coordinator=coord)

    # 20 concurrent misses -> 1 shared DiscoveryTask
    async def _run_one():
        async with factory() as s:
            _, task, _ = await svc.search(s, "Nothing Phone 3a Pro")
            return task.id if task else None

    task_ids = await asyncio.gather(*(_run_one() for _ in range(20)))
    unique_ids = set(task_ids)
    assert len(unique_ids) == 1
    task_id = next(iter(unique_ids))
    assert task_id is not None

    # Poll /api/v1/discovery/{task_id}
    monkeypatch.setattr(main_module, "get_async_session_factory", lambda: factory)
    transport = httpx.ASGITransport(app=main_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        poll_resp = await client.get(f"/api/v1/discovery/{task_id}")
    assert poll_resp.status_code == 200
    assert poll_resp.json()["task_id"] == task_id
    assert poll_resp.json()["status"] == "pending"

    # Negative cache prevents creating another task for junk queries
    _, junk_hash = normalize_query_hash("asdfghjkl-nonexistent-999")
    await coord.set_negative_cache(junk_hash, ttl_seconds=60)
    async with factory() as s:
        resp, new_task, _ = await svc.search(s, "asdfghjkl-nonexistent-999")
        assert new_task is None
        assert resp.discovery["status"] == "negative_cached"

    await engine.dispose()


def test_merge_review_queue_decision():
    a = NormalizedSpecs(brand="Apple", model="iphone-16", storage="128GB")
    b_diff = NormalizedSpecs(brand="Apple", model="iphone-16", storage="256GB")
    b_same = NormalizedSpecs(brand="Apple", model="iphone-16", storage="128GB")

    assert check_listing_merge_candidate(a, b_diff, 0.99) == "SPLIT"
    assert check_listing_merge_candidate(a, b_same, 0.90) == "MERGE"
    assert check_listing_merge_candidate(a, b_same, 0.78) == "REVIEW"


@pytest.mark.asyncio
async def test_admin_store_health_does_not_live_scrape(monkeypatch):
    # Ensure real_adapters() is NEVER called by /api/v1/admin/store-health
    monkeypatch.setattr(main_module.settings, "admin_api_key", "test-admin-key")
    with patch.object(main_module, "real_adapters", side_effect=AssertionError("Must not live scrape on GET!")):
        transport = httpx.ASGITransport(app=main_module.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/api/v1/admin/store-health", headers={"X-Admin-Key": "test-admin-key"})
    assert resp.status_code == 200
    assert "stores" in resp.json()
