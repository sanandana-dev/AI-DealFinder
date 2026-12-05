from __future__ import annotations

import sqlite3
from pathlib import Path

from alembic.config import Config as AlembicConfig
from sqlalchemy import text

from app.cli.migrate_sqlite_to_pg import is_mock_url, run_migration
from app.config import Settings
from app.db_pg import Base, get_async_engine, get_sync_engine


def test_settings_database_url_conversions():
    s = Settings(database_url="postgresql+asyncpg://u:p@db:5432/df")
    assert s.sync_database_url == "postgresql+psycopg://u:p@db:5432/df"
    assert s.async_database_url == "postgresql+asyncpg://u:p@db:5432/df"

    s2 = Settings(database_url="postgresql://u:p@db:5432/df")
    assert s2.async_database_url == "postgresql+asyncpg://u:p@db:5432/df"


def test_sync_engine_and_alembic_config(tmp_path: Path):
    db_file = tmp_path / "pg_sim.sqlite"
    engine = get_sync_engine(f"sqlite:///{db_file}")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT 1")).scalar() == 1
    engine.dispose()

    alembic_ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    cfg = AlembicConfig(str(alembic_ini))
    assert cfg.get_main_option("script_location") == "alembic"
    assert Base.metadata is not None


def test_sqlite_migration_filters_mock_rows_and_preserves_history(tmp_path: Path):
    src = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(src))
    conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT, url TEXT, store_id TEXT)")
    conn.execute("INSERT INTO products VALUES (1, 'Real Phone', 'https://www.amazon.in/dp/B001', 'amazon_in')")
    conn.execute("INSERT INTO products VALUES (2, 'Mock Phone', 'https://shop.example/dp/1', 'mock_store')")
    conn.execute("INSERT INTO products VALUES (3, 'Local Phone', 'http://localhost:8000/dp/2', 'amazon_in')")

    conn.execute("CREATE TABLE price_history (id INTEGER PRIMARY KEY, variant_key TEXT, price REAL, observed_at TEXT)")
    conn.execute("INSERT INTO price_history VALUES (1, 'v1', 59999.0, '2026-10-01T10:00:00+00:00')")

    conn.execute("CREATE TABLE search_cache (cache_key TEXT, payload TEXT)")
    conn.execute("INSERT INTO search_cache VALUES ('k1', '{}')")
    conn.commit()
    conn.close()

    assert is_mock_url("https://shop.example/p/1") is True
    assert is_mock_url("https://www.amazon.in/dp/B001") is False

    summary = run_migration(src, dry_run=True)
    assert summary.products == 1
    assert summary.skipped_mock_rows == 2
    assert summary.price_history == 1
