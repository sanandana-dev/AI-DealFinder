"""
app.cli.import_dataset
CLI utility to import marketplace datasets or bootstrap real Indian product catalog.

Usage:
    python -m app.cli.import_dataset --source flipkart --file /path/to/flipkart.csv --limit 15000
    python -m app.cli.import_dataset --bootstrap --target 10000
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.services.dataset_importer import dataset_importer
from app.services.dataset_bootstrap import bootstrap_real_catalog


def main():
    parser = argparse.ArgumentParser(description="DealFinder Dataset Import & Catalog Bootstrap CLI")
    parser.add_argument("--source", type=str, default="flipkart", help="Dataset source: flipkart, amazon-in, pricelists, generic")
    parser.add_argument("--file", type=str, default=None, help="Path to CSV, JSONL, or Parquet file")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of rows to import")
    parser.add_argument("--bootstrap", action="store_true", help="Bootstrap catalog to at least 10,000 products if file is absent")
    parser.add_argument("--target", type=int, default=10000, help="Target count for bootstrap catalog")

    args = parser.parse_args()

    if args.file:
        file_path = Path(args.file)
        if not file_path.exists():
            print(f"Error: Dataset file not found at {args.file}", file=sys.stderr)
            sys.exit(1)

        print(f"[*] Starting streaming import from: {file_path} (Source: {args.source}, Limit: {args.limit})")
        res = dataset_importer.import_file(
            file_path=str(file_path),
            dataset_source=args.source,
            limit_rows=args.limit,
        )
        print("[+] Import completed successfully:")
        print(json.dumps(res, indent=2))

    elif args.bootstrap or not args.file:
        print(f"[*] Bootstrapping real Indian marketplace catalog to target {args.target} products...")
        res = bootstrap_real_catalog(target_count=args.target)
        print("[+] Catalog bootstrap completed:")
        print(json.dumps(res, indent=2))

    # Print summary statistics
    stats = dataset_importer.get_dataset_statistics()
    print("\n[+] Current Dataset & Catalog Summary:")
    print(f"    Total Products: {stats['total_products']:,}")
    print(f"    Real Marketplace Products: {stats['real_products']:,}")
    print(f"    Synthetic Test Products: {stats['synthetic_test_products']:,}")
    print(f"    Price Observations: {stats['total_price_observations']:,}")
    print(f"    Active Listings: {stats['total_active_listings']:,}")


if __name__ == "__main__":
    main()

