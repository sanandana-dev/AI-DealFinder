"""
Offline tests for SQLite lock handling: init_db waiting/retrying under a
concurrent write lock, idempotent migrations, the busy_timeout pragma, and
isolation of purge_mock_urls failures from startup.
"""
import sqlite3
import threading
import time

import pytest

from app import db


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_lock.db")
    return db.DB_PATH


def test_init_db_retries_when_locked(isolated_db):
    # Start from an initialized (WAL) database so only the lock is under test.
    db.init_db()

    holder_started = threading.Event()
    release_holder = threading.Event()

    def hold_write_lock():
        conn = sqlite3.connect(str(db.DB_PATH), timeout=30)
        try:
            conn.execute("BEGIN IMMEDIATE")
            holder_started.set()
            release_holder.wait(timeout=15)
            conn.commit()
        finally:
            conn.close()

    holder = threading.Thread(target=hold_write_lock)
    holder.start()
    try:
        assert holder_started.wait(timeout=5), "background writer never acquired the lock"

        def release_after_two_seconds():
            time.sleep(2)
            release_holder.set()

        releaser = threading.Thread(target=release_after_two_seconds)
        releaser.start()

        started = time.monotonic()
        db.init_db()  # must wait out the lock (busy timeout / retries), not raise
        elapsed = time.monotonic() - started
        releaser.join()

        assert elapsed >= 1.5, "init_db returned without waiting for the write lock"
    finally:
        release_holder.set()
        holder.join(timeout=20)


def test_init_db_is_idempotent(isolated_db):
    db.init_db()
    db.init_db()
    db.init_db()

    conn = db.get_conn()
    try:
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert {"users", "deals", "price_history", "search_cache"} <= tables

        cols = {row["name"] for row in conn.execute("PRAGMA table_info(price_history)")}
        assert {"product_id", "timestamp", "availability", "seller_name"} <= cols

        # Demo seed must not duplicate across repeated init_db() calls.
        cnt = conn.execute(
            "SELECT COUNT(*) FROM users WHERE email = ?", ("free@gmail.com",)
        ).fetchone()[0]
        assert cnt == 1
    finally:
        conn.close()


def test_get_conn_sets_busy_timeout(isolated_db):
    conn = db.get_conn()
    try:
        timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        assert timeout == 30000
    finally:
        conn.close()


def test_purge_mock_urls_failure_does_not_abort_init(isolated_db, monkeypatch):
    def _explode():
        raise RuntimeError("purge failed")

    monkeypatch.setattr(db, "purge_mock_urls", _explode)
    db.init_db()  # must complete without raising
