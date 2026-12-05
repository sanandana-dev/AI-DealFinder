"""
One-off idempotent SQLite -> PostgreSQL migration CLI.

Rules:
- Migrates: categories, products, offers/deals -> store_listings,
  price_history (preserving exact original timestamps) -> price_observations,
  subscribers, telegram_users.
- Skips: search_cache, seen_deals, and any row matching mock URL patterns
  (.example, localhost, 127.0.0.1, 0.0.0.0, mock_).
- NEVER synthesizes price history.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.db_pg import get_sync_engine
from app.pg_models import (
    Category,
    PriceObservation,
    Product,
    Store,
    StoreListing,
    Subscriber,
    TelegramUser,
)

MOCK_URL_PATTERNS = (".example", "localhost", "127.0.0.1", "0.0.0.0", "mock_")
EXCLUDED_TABLES = {"search_cache", "seen_deals", "scheduler_locks"}

DEFAULT_STORES = [
    ("amazon_in", "Amazon.in", 1, "api_or_playwright", "https://www.amazon.in"),
    ("flipkart", "Flipkart", 1, "api_or_http", "https://www.flipkart.com"),
    ("croma", "Croma", 2, "http", "https://www.croma.com"),
    ("reliance_digital", "Reliance Digital", 3, "playwright", "https://www.reliancedigital.in"),
    ("tatacliq", "Tata CLiQ", 1, "affiliate_feed", "https://www.tatacliq.com"),
    ("snapdeal", "Snapdeal", 2, "http", "https://www.snapdeal.com"),
    ("desidime", "DesiDime", 2, "lead_feed", "https://www.desidime.com"),
]


def is_mock_url(url: Optional[str]) -> bool:
    if not url:
        return False
    lowered = url.lower()
    return any(pat in lowered for pat in MOCK_URL_PATTERNS)


@dataclass
class MigrationSummary:
    categories: int = 0
    products: int = 0
    offers: int = 0
    price_history: int = 0
    subscribers: int = 0
    telegram_users: int = 0
    source_health: int = 0
    skipped_mock_rows: int = 0


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    cur = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    )
    return cur.fetchone() is not None


def _parse_dt(val: Optional[str]) -> datetime:
    if not val:
        return datetime.now(timezone.utc)
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def _fetch_filtered_rows(
    conn: sqlite3.Connection,
    table_name: str,
    url_columns: tuple[str, ...] = ("url", "affiliate_url", "store_url"),
) -> tuple[List[Dict[str, Any]], int]:
    if table_name in EXCLUDED_TABLES or not _table_exists(conn, table_name):
        return [], 0

    conn.row_factory = sqlite3.Row
    rows = conn.execute(f"SELECT * FROM {table_name}").fetchall()
    kept: List[Dict[str, Any]] = []
    skipped = 0
    for row in rows:
        d = dict(row)
        if any(is_mock_url(d.get(col)) for col in url_columns if col in d):
            skipped += 1
            continue
        if str(d.get("store_id") or "").lower().startswith("mock"):
            skipped += 1
            continue
        kept.append(d)
    return kept, skipped


def run_migration(
    sqlite_path: Path,
    pg_url: Optional[str] = None,
    dry_run: bool = False,
) -> MigrationSummary:
    if not sqlite_path.exists():
        raise FileNotFoundError(f"SQLite DB not found: {sqlite_path}")

    summary = MigrationSummary()
    sconn = sqlite3.connect(str(sqlite_path))
    try:
        categories, s1 = _fetch_filtered_rows(sconn, "categories", url_columns=())
        products, s2 = _fetch_filtered_rows(sconn, "products")
        offers, s3 = _fetch_filtered_rows(sconn, "offers")
        history, s4 = _fetch_filtered_rows(sconn, "price_history", url_columns=())
        subscribers, s5 = _fetch_filtered_rows(sconn, "subscribers", url_columns=())
        tg_users, s6 = _fetch_filtered_rows(sconn, "telegram_users", url_columns=())
        src_health, s7 = _fetch_filtered_rows(sconn, "source_health", url_columns=())

        summary.categories = len(categories)
        summary.products = len(products)
        summary.offers = len(offers)
        summary.price_history = len(history)
        summary.subscribers = len(subscribers)
        summary.telegram_users = len(tg_users)
        summary.source_health = len(src_health)
        summary.skipped_mock_rows = s1 + s2 + s3 + s4 + s5 + s6 + s7

        if dry_run:
            return summary

        engine = get_sync_engine(pg_url)
        with Session(engine) as session:
            # 1. Seed default stores
            known_stores = set()
            for sid, name, tier, stype, base_url in DEFAULT_STORES:
                known_stores.add(sid)
                if session.get(Store, sid) is None:
                    session.add(Store(id=sid, name=name, tier=tier, source_type=stype, base_url=base_url))

            # 2. Categories
            for c in categories:
                slug = str(c.get("slug") or c.get("id") or "").strip()
                if not slug or session.get(Category, slug) is not None:
                    continue
                q_raw = c.get("queries_json") or "[]"
                try:
                    q_list = json.loads(q_raw) if isinstance(q_raw, str) else list(q_raw)
                except Exception:
                    q_list = []
                session.add(
                    Category(
                        slug=slug,
                        display_name=str(c.get("display_name") or slug.title()),
                        icon=c.get("icon"),
                        queries_json=q_list,
                    )
                )

            # 3. Products
            vkey_to_product: Dict[str, Product] = {}
            for p in products:
                vkey = str(p.get("variant_key") or p.get("product_id") or p.get("id") or "").strip()
                if not vkey or vkey in vkey_to_product:
                    continue
                prod = Product(
                    variant_key=vkey[:255],
                    brand=p.get("brand"),
                    model=p.get("model"),
                    category=p.get("category"),
                    canonical_title=str(p.get("title") or p.get("canonical_title") or vkey)[:512],
                    normalized_specs={},
                    canonical_image=p.get("image_url"),
                )
                session.add(prod)
                vkey_to_product[vkey] = prod
            session.flush()

            # 4. Offers -> StoreListings
            listing_by_vkey_store: Dict[tuple[str, str], StoreListing] = {}
            seen_urls: set[tuple[str, str]] = set()
            for o in offers:
                sid = str(o.get("store_id") or "unknown").strip().lower()
                if sid not in known_stores:
                    session.add(Store(id=sid, name=str(o.get("store_name") or sid), base_url="https://unknown.invalid"))
                    known_stores.add(sid)
                url = str(o.get("url") or "").strip()
                if not url or (sid, url) in seen_urls:
                    continue
                seen_urls.add((sid, url))
                vkey = str(o.get("variant_key") or "").strip()
                prod = vkey_to_product.get(vkey)
                listing = StoreListing(
                    product_id=prod.id if prod else None,
                    store_id=sid,
                    product_url=url[:1024],
                    store_sku=o.get("sku"),
                    source_title=str(o.get("source_title") or o.get("title") or url)[:512],
                    seller_name=o.get("seller_name"),
                    seller_rating=o.get("seller_rating"),
                    image_url=o.get("image_url"),
                )
                session.add(listing)
                listing_by_vkey_store[(vkey, sid)] = listing
            session.flush()

            # 5. PriceHistory -> PriceObservations (preserving exact timestamps)
            for h in history:
                price_val = h.get("price")
                if price_val is None or float(price_val) <= 0:
                    continue
                vkey = str(h.get("variant_key") or "").strip()
                sid = str(h.get("store_id") or "unknown").strip().lower()
                listing = listing_by_vkey_store.get((vkey, sid))
                if listing is None:
                    continue
                session.add(
                    PriceObservation(
                        listing_id=listing.id,
                        observed_at=_parse_dt(h.get("observed_at")),
                        price=float(price_val),
                        mrp=float(h["mrp"]) if h.get("mrp") else None,
                        availability=str(h.get("availability") or "in_stock"),
                        extraction_method="migrated_sqlite",
                        source_tier=2,
                    )
                )

            # 6. Subscribers & Telegram Users
            for sub in subscribers:
                cid = str(sub.get("chat_id") or "").strip()
                if cid and session.get(Subscriber, cid) is None:
                    session.add(Subscriber(chat_id=cid))

            for tu in tg_users:
                cid = str(tu.get("chat_id") or "").strip()
                if cid and session.get(TelegramUser, cid) is None:
                    session.add(TelegramUser(chat_id=cid, tier=str(tu.get("tier") or "free")))

            session.commit()
        return summary
    finally:
        sconn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate DealFinder SQLite data to PostgreSQL")
    parser.add_argument("--sqlite-path", default="app/dealfinder.db", help="Path to source SQLite DB")
    parser.add_argument("--pg-url", default=None, help="Override target PostgreSQL sync URL")
    parser.add_argument("--dry-run", action="store_true", help="Inspect counts without writing to PostgreSQL")
    args = parser.parse_args()

    res = run_migration(Path(args.sqlite_path), pg_url=args.pg_url, dry_run=args.dry_run)
    print(f"Migration summary (dry_run={args.dry_run}): {res}")


if __name__ == "__main__":
    main()
