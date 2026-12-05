from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cli.migrate_sqlite_to_pg import run_migration
from app.config import settings
from app.db_pg import get_sync_engine
from app.pg_models import (
    BankOffer,
    DiscoveryTask,
    DomainState,
    MatchReviewItem,
    PriceObservation,
    Product,
    RawExtraction,
    ScrapeRun,
    Store,
    StoreListing,
)


def test_alembic_upgrade_and_core_models(tmp_path: Path, monkeypatch):
    target_db = tmp_path / "phase2_schema.sqlite"
    sync_url = f"sqlite:///{target_db}"
    monkeypatch.setattr(settings, "database_url", sync_url)

    backend_dir = Path(__file__).resolve().parent.parent
    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_command.upgrade(alembic_cfg, "head")

    engine = get_sync_engine(sync_url)
    with Session(engine) as session:
        store = Store(id="amazon_in", name="Amazon.in", tier=1, source_type="api", base_url="https://www.amazon.in")
        prod = Product(
            variant_key="apple-iphone-15-128gb",
            brand="Apple",
            model="iPhone 15",
            category="smartphones",
            canonical_title="Apple iPhone 15 (128GB)",
            normalized_specs={"storage": "128GB"},
        )
        session.add_all([store, prod])
        session.flush()

        listing = StoreListing(
            product_id=prod.id,
            store_id="amazon_in",
            product_url="https://www.amazon.in/dp/B0CHX1W1XY",
            store_sku="B0CHX1W1XY",
            source_title="Apple iPhone 15 (128 GB) - Black",
            seller_name="Appario Retail",
        )
        session.add(listing)
        session.flush()

        ev = RawExtraction(
            listing_id=listing.id,
            store_id="amazon_in",
            raw_payload={"price_text": "₹65,999"},
            http_status=200,
        )
        session.add(ev)
        session.flush()

        obs = PriceObservation(
            listing_id=listing.id,
            price=65999.0,
            mrp=79900.0,
            availability="in_stock",
            extraction_method="structured_data",
            source_tier=1,
            evidence_id=ev.id,
        )
        offer = BankOffer(
            store_id="amazon_in",
            listing_id=listing.id,
            product_id=prod.id,
            bank="HDFC",
            card_type="credit",
            discount_type="flat",
            discount_value=4000.0,
            min_transaction=50000.0,
            is_deterministic=True,
            terms_text="Flat ₹4,000 instant discount on HDFC Credit Cards above ₹50,000",
        )
        task = DiscoveryTask(
            id="task-1",
            query_hash="abc123",
            raw_query="iPhone 15 128GB",
            normalized_query="iphone-15-128gb",
            status="completed",
        )
        run = ScrapeRun(job_type="discovery", domain="amazon.in", tier=1, status="success", http_status=200)
        ds = DomainState(domain="amazon.in", status="CLOSED", consecutive_restrictions=0)
        review = MatchReviewItem(listing_id=listing.id, candidate_product_id=prod.id, confidence=0.77)

        session.add_all([obs, offer, task, run, ds, review])
        session.commit()

        # Verify unique constraint on (store_id, store_sku)
        dup = StoreListing(
            product_id=prod.id,
            store_id="amazon_in",
            product_url="https://www.amazon.in/dp/B0CHX1W1XY?ref=dup",
            store_sku="B0CHX1W1XY",
            source_title="Duplicate SKU",
        )
        session.add(dup)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    engine.dispose()


def test_end_to_end_sqlite_migration_into_phase2_schema(tmp_path: Path, monkeypatch):
    src = tmp_path / "legacy.db"
    sconn = sqlite3.connect(str(src))
    sconn.execute("CREATE TABLE categories (slug TEXT PRIMARY KEY, display_name TEXT, icon TEXT, queries_json TEXT)")
    sconn.execute("INSERT INTO categories VALUES ('smartphones', 'Smartphones', '📱', '[\"iphone 15\"]')")
    sconn.execute("CREATE TABLE products (variant_key TEXT, title TEXT, brand TEXT, category TEXT, url TEXT, store_id TEXT)")
    sconn.execute("INSERT INTO products VALUES ('v1', 'iPhone 15 128GB', 'Apple', 'smartphones', 'https://www.amazon.in/dp/B01', 'amazon_in')")
    sconn.execute("INSERT INTO products VALUES ('v_mock', 'Fake', 'Fake', 'smartphones', 'https://shop.example/p/1', 'mock_store')")
    sconn.execute("CREATE TABLE offers (variant_key TEXT, store_id TEXT, store_name TEXT, url TEXT, sku TEXT, source_title TEXT)")
    sconn.execute("INSERT INTO offers VALUES ('v1', 'amazon_in', 'Amazon.in', 'https://www.amazon.in/dp/B01', 'B01', 'iPhone 15 128GB')")
    sconn.execute("CREATE TABLE price_history (variant_key TEXT, store_id TEXT, price REAL, mrp REAL, observed_at TEXT, availability TEXT)")
    sconn.execute("INSERT INTO price_history VALUES ('v1', 'amazon_in', 64999.0, 79900.0, '2026-10-05T12:00:00+00:00', 'in_stock')")
    sconn.commit()
    sconn.close()

    target_db = tmp_path / "migrated.sqlite"
    target_url = f"sqlite:///{target_db}"
    monkeypatch.setattr(settings, "database_url", target_url)

    backend_dir = Path(__file__).resolve().parent.parent
    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_command.upgrade(alembic_cfg, "head")

    summary = run_migration(src, pg_url=target_url, dry_run=False)
    assert summary.products == 1
    assert summary.skipped_mock_rows == 1
    assert summary.price_history == 1

    engine = get_sync_engine(target_url)
    with Session(engine) as session:
        obs = session.scalars(select(PriceObservation)).all()
        assert len(obs) == 1
        assert obs[0].price == 64999.0
        # Preserve original timestamp (Oct 5, 2026)
        assert obs[0].observed_at.year == 2026
        assert obs[0].observed_at.month == 10
        assert obs[0].observed_at.day == 5
    engine.dispose()
