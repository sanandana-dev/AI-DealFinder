"""
Database migration & cleanup script for DealFinder product image URLs.

Safely upgrades insecure http:// URLs to https:// on trusted CDNs (primarily assets.myntassets.com)
in deals, products, and search_cache tables.

Supports dry-run mode (--dry-run) and execution mode (--apply).
"""
import argparse
import logging
import os
import sqlite3
import sys

# Ensure backend app is importable
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app import db

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("migrate_image_protocols")


def run_migration(dry_run: bool = True):
    conn = db.get_conn()

    logger.info("Starting database image URL audit (dry_run=%s)...", dry_run)

    # 1. Deals table audit
    deals_count = conn.execute(
        "SELECT count(*) FROM deals WHERE image_url LIKE 'http://assets.myntassets.com%'"
    ).fetchone()[0]

    # 2. Products table audit
    products_count = conn.execute(
        "SELECT count(*) FROM products WHERE image_url LIKE 'http://assets.myntassets.com%'"
    ).fetchone()[0]

    # 3. Search cache audit
    cache_count = conn.execute(
        "SELECT count(*) FROM search_cache WHERE response_json LIKE '%http://assets.myntassets.com%'"
    ).fetchone()[0]

    logger.info("=== DRY-RUN REPORT ===")
    logger.info("Deals to update: %d", deals_count)
    logger.info("Products to update: %d", products_count)
    logger.info("Search cache rows to update: %d", cache_count)

    # Check for any other http:// URLs in deals
    other_deals = conn.execute(
        "SELECT id, product_title, image_url FROM deals WHERE image_url LIKE 'http://%' AND image_url NOT LIKE 'http://assets.myntassets.com%' LIMIT 10"
    ).fetchall()
    if other_deals:
        logger.info("Other http:// URLs in deals (%d found):", len(other_deals))
        for r in other_deals:
            logger.info("  Deal %s: %s -> %s", r[0], r[1][:30], r[2])
    else:
        logger.info("No other non-Myntra http:// URLs found in deals table.")

    if dry_run:
        logger.info("Dry-run complete. No changes made to database.")
        return {
            "dry_run": True,
            "deals_count": deals_count,
            "products_count": products_count,
            "cache_count": cache_count,
        }

    logger.info("Applying database updates...")
    with db._lock:
        cursor = conn.cursor()

        # Update deals
        cursor.execute(
            """
            UPDATE deals
            SET image_url = replace(image_url, 'http://assets.myntassets.com', 'https://assets.myntassets.com')
            WHERE image_url LIKE 'http://assets.myntassets.com%'
            """
        )
        updated_deals = cursor.rowcount
        logger.info("Updated %d rows in 'deals' table.", updated_deals)

        # Update products
        cursor.execute(
            """
            UPDATE products
            SET image_url = replace(image_url, 'http://assets.myntassets.com', 'https://assets.myntassets.com')
            WHERE image_url LIKE 'http://assets.myntassets.com%'
            """
        )
        updated_products = cursor.rowcount
        logger.info("Updated %d rows in 'products' table.", updated_products)

        # Update search_cache
        cursor.execute(
            """
            UPDATE search_cache
            SET response_json = replace(response_json, 'http://assets.myntassets.com', 'https://assets.myntassets.com')
            WHERE response_json LIKE '%http://assets.myntassets.com%'
            """
        )
        updated_cache = cursor.rowcount
        logger.info("Updated %d rows in 'search_cache' table.", updated_cache)

        conn.commit()

    logger.info("Migration applied successfully!")
    return {
        "dry_run": False,
        "deals_updated": updated_deals,
        "products_updated": updated_products,
        "cache_updated": updated_cache,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Migrate http:// image URLs to https://")
    parser.add_argument("--apply", action="store_true", help="Apply changes (default is dry-run)")
    args = parser.parse_args()

    run_migration(dry_run=not args.apply)
