"""
Phase 0 Regression and Foundations Test Suite.

Validates:
1. Orchestrator adapter exception isolation: when one adapter raises or times out,
   other adapters' results still return and logger is defined.
2. LRUDict bounding for _last_results_index.
3. Security headers (CSP, Referrer-Policy) in FastAPI responses.
4. Database migrations runner with automatic SQLite online backup, transaction
   isolation, and additive validation.
"""
import asyncio
import pytest
from pathlib import Path
from fastapi.testclient import TestClient

from app.main import app, _last_results_index, LRUDict
from app.models import Availability, RawOffer, ScrapeResult, StoreStatus
from app.adapters.base import BaseStoreAdapter
from app.orchestrator import run_search, logger as orch_logger
from app.migrations.runner import (
    backup_database,
    restore_backup,
    get_applied_migrations,
    get_pending_migrations,
    run_pending_migrations,
    validate_additive_sql,
)


# ---------------------------------------------------------------------------
# 1. Orchestrator Adapter Isolation Tests
# ---------------------------------------------------------------------------

class RaisingAdapter(BaseStoreAdapter):
    store_id = "raising_store"
    store_name = "Raising Store"

    async def search(self, query: str) -> ScrapeResult:
        raise RuntimeError("Unexpected failure during adapter scraping")


class TimingOutAdapter(BaseStoreAdapter):
    store_id = "timeout_store"
    store_name = "Timeout Store"

    async def search(self, query: str) -> ScrapeResult:
        await asyncio.sleep(20.0)
        return ScrapeResult(store_id=self.store_id, store_name=self.store_name, status=StoreStatus.SUCCESS, offers=[])


class SuccessfulAdapter(BaseStoreAdapter):
    store_id = "ok_store"
    store_name = "OK Store"

    async def search(self, query: str) -> ScrapeResult:
        offer = RawOffer(
            store_id=self.store_id,
            store_name=self.store_name,
            source_title="Test Product 16GB RAM 512GB SSD",
            url="https://example.com/p1",
            raw_price=45000.0,
            availability=Availability.IN_STOCK,
        )
        return ScrapeResult(store_id=self.store_id, store_name=self.store_name, status=StoreStatus.SUCCESS, offers=[offer])


@pytest.mark.asyncio
async def test_orchestrator_logger_defined():
    """Verify logger is defined in orchestrator module and usable."""
    assert orch_logger is not None
    assert orch_logger.name == "dealfinder.orchestrator"


@pytest.mark.asyncio
async def test_orchestrator_adapter_exception_isolation():
    """Verify that when an adapter raises an exception, other adapters' results are preserved."""
    adapters = [RaisingAdapter(), SuccessfulAdapter()]
    resp = await run_search("laptop", adapters, use_cache=False)
    assert resp.sources_checked == 2
    assert resp.sources_successful == 1
    assert len(resp.results) >= 1
    assert resp.results[0].best_offer.store_id == "ok_store"


@pytest.mark.asyncio
async def test_orchestrator_adapter_timeout_isolation(monkeypatch):
    """Verify that when an adapter times out, other adapters' results are preserved."""
    from app.config import settings
    monkeypatch.setattr(settings, "interactive_scraper_timeout_seconds", 0.1)
    monkeypatch.setattr(settings, "adapter_timeout_seconds", 0.1)

    adapters = [TimingOutAdapter(), SuccessfulAdapter()]
    resp = await run_search("laptop", adapters, use_cache=False)
    assert resp.sources_checked == 2
    assert resp.sources_successful == 1
    assert len(resp.results) >= 1
    assert resp.results[0].best_offer.store_id == "ok_store"


# ---------------------------------------------------------------------------
# 2. LRUDict & Cache Capping Tests
# ---------------------------------------------------------------------------

def test_lru_dict_capping():
    """Verify LRUDict respects maximum capacity and evicts oldest items."""
    cache = LRUDict(capacity=3)
    cache["a"] = 1
    cache["b"] = 2
    cache["c"] = 3
    assert len(cache) == 3

    # Adding 4th item evicts 'a'
    cache["d"] = 4
    assert len(cache) == 3
    assert "a" not in cache
    assert cache.get("b") == 2
    assert cache.get("c") == 3
    assert cache.get("d") == 4

    # Accessing 'b' makes 'c' the oldest
    _ = cache.get("b")
    cache["e"] = 5
    assert len(cache) == 3
    assert "c" not in cache
    assert "b" in cache


def test_main_last_results_index_is_bounded():
    """Verify _last_results_index in main is an LRUDict with capacity 1000."""
    assert isinstance(_last_results_index, LRUDict)
    assert _last_results_index.capacity == 1000


# ---------------------------------------------------------------------------
# 3. Security Headers Middleware Tests
# ---------------------------------------------------------------------------

def test_security_headers_present():
    """Verify CSP and Referrer-Policy headers are attached to responses."""
    client = TestClient(app)
    res = client.get("/api/v1/health")
    assert res.status_code == 200
    assert "strict-origin-when-cross-origin" in res.headers.get("referrer-policy", "")
    assert "default-src 'self'" in res.headers.get("content-security-policy", "")


# ---------------------------------------------------------------------------
# 4. Migrations Runner Tests
# ---------------------------------------------------------------------------

def test_migrations_additive_sql_validation():
    """Verify that DROP and destructive statements are rejected."""
    valid_sql = "CREATE TABLE test (id INT); ALTER TABLE test ADD COLUMN name TEXT;"
    validate_additive_sql(valid_sql)  # should not raise

    with pytest.raises(ValueError, match="Disallowed non-additive statement"):
        validate_additive_sql("DROP TABLE test;")

    with pytest.raises(ValueError, match="Disallowed non-additive statement"):
        validate_additive_sql("ALTER TABLE test DROP COLUMN name;")


def test_migrations_runner_online_backup_and_apply(tmp_path, monkeypatch):
    """Verify database migrations runner performs online backup and applies pending migrations."""
    from app import db as db_module
    import sqlite3

    db_path = tmp_path / "test_mig.db"
    monkeypatch.setattr(db_module, "DB_PATH", db_path)

    # Initialize a dummy DB with schema_migrations
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE dummy_items (id INT, name TEXT);")
    conn.execute("INSERT INTO dummy_items VALUES (1, 'item1');")
    conn.commit()
    conn.close()

    # Create a temporary migration script
    mig_dir = tmp_path / "migrations"
    mig_dir.mkdir()
    mig1 = mig_dir / "0001_test_add.sql"
    mig1.write_text("CREATE TABLE added_table (id INT PRIMARY KEY, title TEXT);", encoding="utf-8")

    # Run pending migrations
    applied = run_pending_migrations(backup=True, migrations_dir=mig_dir)
    assert applied == ["0001_test_add"]

    # Verify backup exists
    bak_path = db_path.with_name(f"{db_path.name}.bak")
    assert bak_path.exists()

    # Verify migration was tracked in schema_migrations
    conn = sqlite3.connect(str(db_path))
    rows = conn.execute("SELECT version FROM schema_migrations;").fetchall()
    conn.close()
    assert [r[0] for r in rows] == ["0001_test_add"]

    # Running again yields no pending
    pending = get_pending_migrations(migrations_dir=mig_dir)
    assert pending == []
