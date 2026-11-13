"""
DealFinder additive database migrations runner.

Rules:
1. Dynamic DB path: reads app.db.DB_PATH at call time (so tests can monkeypatch it).
2. Automatic SQLite online backup before applying any pending migrations.
3. Additive migrations only: no DROP TABLE/COLUMN/VIEW statements allowed in migration scripts.
4. One transaction per migration: schema_migrations tracking with rollback on failure.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger("dealfinder.migrations")

MIGRATIONS_DIR = Path(__file__).parent
_lock = threading.Lock()


def get_db_path() -> Path:
    """Read db.DB_PATH dynamically at call time."""
    from .. import db
    return Path(db.DB_PATH)


def backup_database(db_path: Optional[Path] = None) -> Optional[Path]:
    """Perform an automatic SQLite online backup to a .bak file.
    
    Uses the native SQLite backup API (safe under concurrent readers).
    """
    path = db_path or get_db_path()
    if not path.exists():
        return None

    backup_path = path.with_name(f"{path.name}.bak")
    src = sqlite3.connect(str(path), timeout=30.0)
    try:
        dst = sqlite3.connect(str(backup_path), timeout=30.0)
        try:
            src.backup(dst)
            logger.info("Created SQLite online backup at %s", backup_path)
        finally:
            dst.close()
    finally:
        src.close()

    return backup_path


def restore_backup(backup_path: Path, target_path: Optional[Path] = None) -> Path:
    """Restore database from an SQLite online backup file."""
    dest = target_path or get_db_path()
    if not backup_path.exists():
        raise FileNotFoundError(f"Backup file not found: {backup_path}")

    src = sqlite3.connect(str(backup_path), timeout=30.0)
    try:
        dst = sqlite3.connect(str(dest), timeout=30.0)
        try:
            src.backup(dst)
            logger.info("Restored database from backup %s to %s", backup_path, dest)
        finally:
            dst.close()
    finally:
        src.close()
    return dest


def ensure_schema_migrations_table(conn: sqlite3.Connection) -> None:
    """Create the schema_migrations tracking table if missing."""
    conn.execute("""
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version TEXT PRIMARY KEY,
        applied_at TEXT NOT NULL
    );
    """)


def get_applied_migrations(conn: Optional[sqlite3.Connection] = None) -> List[str]:
    """Return sorted list of already-applied migration versions."""
    close_after = False
    if conn is None:
        db_path = get_db_path()
        if not db_path.exists():
            return []
        conn = sqlite3.connect(str(db_path), timeout=30.0)
        close_after = True

    try:
        ensure_schema_migrations_table(conn)
        rows = conn.execute("SELECT version FROM schema_migrations ORDER BY version ASC").fetchall()
        return [row[0] for row in rows]
    finally:
        if close_after and conn:
            conn.close()


def get_pending_migrations(
    migrations_dir: Optional[Path] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> List[Path]:
    """Find unapplied *.sql files (excluding *.down.sql) in migrations directory."""
    mdir = migrations_dir or MIGRATIONS_DIR
    if not mdir.exists():
        return []

    applied = set(get_applied_migrations(conn))
    candidates = sorted(
        [
            f for f in mdir.glob("*.sql")
            if not f.name.endswith(".down.sql")
            and not f.name.endswith("_pg.sql")
            and not f.name.endswith(".pg.sql")
            and not f.name.startswith(".")
        ],
        key=lambda p: p.name,
    )

    pending: List[Path] = []
    for file_path in candidates:
        version = file_path.stem
        if version not in applied:
            pending.append(file_path)
    return pending


def validate_additive_sql(sql_content: str) -> None:
    """Ensure that the migration contains only additive statements.
    
    Strictly forbids DROP TABLE, DROP COLUMN, DROP VIEW, DROP DATABASE, TRUNCATE.
    """
    cleaned = re.sub(r"--[^\n]*", " ", sql_content)
    cleaned = re.sub(r"/\*.*?\*/", " ", cleaned, flags=re.DOTALL)
    disallowed_patterns = [
        r"\bDROP\s+TABLE\b",
        r"\bDROP\s+COLUMN\b",
        r"\bDROP\s+VIEW\b",
        r"\bDROP\s+DATABASE\b",
        r"\bTRUNCATE\s+TABLE\b",
    ]
    for pattern in disallowed_patterns:
        if re.search(pattern, cleaned, re.IGNORECASE):
            raise ValueError(
                f"Disallowed non-additive statement matching '{pattern}' found in migration script. "
                "Only additive migrations are permitted."
            )


def apply_migration(
    migration_file: Path,
    conn: sqlite3.Connection,
) -> str:
    """Apply a single migration file within an isolated transaction."""
    version = migration_file.stem
    sql_text = migration_file.read_text(encoding="utf-8")
    validate_additive_sql(sql_text)

    ensure_schema_migrations_table(conn)
    now_iso = datetime.now(timezone.utc).isoformat()

    conn.execute("BEGIN IMMEDIATE;")
    try:
        conn.executescript(sql_text)
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?);",
            (version, now_iso),
        )
        conn.commit()
        logger.info("Successfully applied migration %s", version)
        return version
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        logger.error("Failed to apply migration %s: %s", version, exc)
        raise RuntimeError(f"Migration {version} failed: {exc}") from exc


def run_pending_migrations(
    backup: bool = True,
    migrations_dir: Optional[Path] = None,
) -> List[str]:
    """Run all pending migrations with an automatic online backup beforehand."""
    with _lock:
        db_path = get_db_path()
        mdir = migrations_dir or MIGRATIONS_DIR

        # Open connection
        conn = sqlite3.connect(str(db_path), timeout=30.0, check_same_thread=False)
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 30000;")
        try:
            pending = get_pending_migrations(mdir, conn=conn)
            if not pending:
                return []

            if backup and db_path.exists():
                backup_database(db_path)

            applied_versions: List[str] = []
            for mfile in pending:
                version = apply_migration(mfile, conn)
                applied_versions.append(version)

            return applied_versions
        finally:
            conn.close()
