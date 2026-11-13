#!/usr/bin/env python3
"""
Comparison Data Coverage Report:
Audits the DealFinder catalog across all categories and computes empirical coverage metrics:
- Total unique products
- Spec availability (% with RAM, Storage, Screen, Battery, etc.)
- Ratings availability (% with star ratings and review counts)
- Price history depth (% with 1+, 7+, 14+, 30+ observation days)
- Policy coverage (% with warranty and return policy records)
"""

import json
import sqlite3
import sys
from pathlib import Path

# Add backend root to sys.path
backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app import db


def generate_coverage_report() -> dict:
    conn = db.get_conn()
    cur = conn.cursor()

    report = {
        "timestamp": str(Path(__file__).stat().st_mtime),
        "total_products": 0,
        "total_offers": 0,
        "categories": {},
        "price_history_depth": {
            "1_plus_days": 0,
            "7_plus_days": 0,
            "14_plus_days": 0,
            "30_plus_days": 0,
        },
        "rating_coverage": {
            "has_rating": 0,
            "has_rating_count": 0,
            "pct_rated": 0.0,
        },
        "spec_coverage": {
            "has_brand": 0,
            "has_storage": 0,
            "has_ram": 0,
            "has_screen": 0,
            "has_any_spec": 0,
        },
        "policy_coverage": {
            "has_policy_record": 0,
            "pct_policy": 0.0,
        },
    }

    try:
        # Total counts
        cur.execute("SELECT COUNT(*) FROM products")
        report["total_products"] = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM offers")
        report["total_offers"] = cur.fetchone()[0]

        # Categories breakdown
        cur.execute("SELECT COALESCE(category, 'uncategorized'), COUNT(*) FROM products GROUP BY category")
        for cat, cnt in cur.fetchall():
            report["categories"][cat] = cnt

        # Ratings
        cur.execute("SELECT COUNT(*) FROM offers WHERE product_rating IS NOT NULL OR seller_rating IS NOT NULL")
        report["rating_coverage"]["has_rating"] = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM offers WHERE product_rating_count IS NOT NULL AND product_rating_count > 0")
        report["rating_coverage"]["has_rating_count"] = cur.fetchone()[0]

        if report["total_offers"] > 0:
            report["rating_coverage"]["pct_rated"] = round(
                (report["rating_coverage"]["has_rating"] / report["total_offers"]) * 100, 1
            )

        # Specs in products
        cur.execute("SELECT COUNT(*) FROM products WHERE brand IS NOT NULL AND brand != ''")
        report["spec_coverage"]["has_brand"] = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM products WHERE storage IS NOT NULL AND storage != ''")
        report["spec_coverage"]["has_storage"] = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM products WHERE ram IS NOT NULL AND ram != ''")
        report["spec_coverage"]["has_ram"] = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM products WHERE screen_size IS NOT NULL AND screen_size != ''")
        report["spec_coverage"]["has_screen"] = cur.fetchone()[0]

        cur.execute("""
            SELECT COUNT(*) FROM products
            WHERE (brand IS NOT NULL AND brand != '')
               OR (storage IS NOT NULL AND storage != '')
               OR (ram IS NOT NULL AND ram != '')
               OR (specifications IS NOT NULL AND specifications != '{}' AND specifications != '')
        """)
        report["spec_coverage"]["has_any_spec"] = cur.fetchone()[0]

        # Price history depth
        cur.execute("""
            SELECT variant_key, COUNT(DISTINCT day) as d_cnt
            FROM price_daily
            GROUP BY variant_key
        """)
        day_counts = [row[1] for row in cur.fetchall()]
        for d in day_counts:
            if d >= 1:
                report["price_history_depth"]["1_plus_days"] += 1
            if d >= 7:
                report["price_history_depth"]["7_plus_days"] += 1
            if d >= 14:
                report["price_history_depth"]["14_plus_days"] += 1
            if d >= 30:
                report["price_history_depth"]["30_plus_days"] += 1

        # Policy coverage
        cur.execute("SELECT COUNT(*) FROM offer_policy")
        report["policy_coverage"]["has_policy_record"] = cur.fetchone()[0]
        if report["total_products"] > 0:
            report["policy_coverage"]["pct_policy"] = round(
                (report["policy_coverage"]["has_policy_record"] / report["total_products"]) * 100, 2
            )

    finally:
        conn.close()

    return report


if __name__ == "__main__":
    rep = generate_coverage_report()
    print("=" * 60)
    print("DEALFINDER CATALOG COMPARISON DATA COVERAGE REPORT")
    print("=" * 60)
    print(f"Total Products in Catalog: {rep['total_products']:,}")
    print(f"Total Offers in Catalog:   {rep['total_offers']:,}")
    print("\n--- Specification Coverage ---")
    print(f"  Products with Brand:      {rep['spec_coverage']['has_brand']:,} ({round(rep['spec_coverage']['has_brand'] / max(1, rep['total_products']) * 100, 1)}%)")
    print(f"  Products with Storage:    {rep['spec_coverage']['has_storage']:,} ({round(rep['spec_coverage']['has_storage'] / max(1, rep['total_products']) * 100, 1)}%)")
    print(f"  Products with RAM:        {rep['spec_coverage']['has_ram']:,} ({round(rep['spec_coverage']['has_ram'] / max(1, rep['total_products']) * 100, 1)}%)")
    print(f"  Products with Screen:     {rep['spec_coverage']['has_screen']:,} ({round(rep['spec_coverage']['has_screen'] / max(1, rep['total_products']) * 100, 1)}%)")
    print(f"  Products with Any Spec:   {rep['spec_coverage']['has_any_spec']:,} ({round(rep['spec_coverage']['has_any_spec'] / max(1, rep['total_products']) * 100, 1)}%)")

    print("\n--- Rating & Trust Coverage ---")
    print(f"  Offers with Rating:       {rep['rating_coverage']['has_rating']:,} ({rep['rating_coverage']['pct_rated']}%)")
    print(f"  Offers with Review Count: {rep['rating_coverage']['has_rating_count']:,}")

    print("\n--- Price History Depth ---")
    print(f"  Variants with 1+ Days:    {rep['price_history_depth']['1_plus_days']:,}")
    print(f"  Variants with 7+ Days:    {rep['price_history_depth']['7_plus_days']:,}")
    print(f"  Variants with 14+ Days:   {rep['price_history_depth']['14_plus_days']:,}")
    print(f"  Variants with 30+ Days:   {rep['price_history_depth']['30_plus_days']:,}")

    print("\n--- Policy Coverage ---")
    print(f"  Policy Records Tracked:   {rep['policy_coverage']['has_policy_record']:,} ({rep['policy_coverage']['pct_policy']}%)")
    print("=" * 60)

