"""
End-to-End Real Backend Search Verification (Phase 22).
Runs all 8 specified queries through the actual DealFinder search pipeline:
- Real store adapters (Amazon, Flipkart, Myntra, Ajio, Meesho, Croma, etc.)
- Query Normalization
- Intent Extraction
- Structured Shopping Intent
- Generated Store Queries
- Store Search & Scrape
- Product Extraction & Constraint Filtering
- Ranking / Deal Score
- Results & Timing
"""
import asyncio
import json
import sys
import time

import os
import sys

sys.path.insert(0, os.path.abspath("."))

try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from app.query_parser import parse_query
from app.search.router import search_router


QUERIES = [
    "shirts for boys under 500rs",
    "shirt for boys 9 to 10 years",
    "mobile phones under 35000rs",
    "laptops under 70000",
    "women dresses under 1500",
    "gaming laptops under 60000",
    "black nike shoes for men under 5000",
    "samsung 5g phone under 30000",
]


async def run_one(query: str):
    print("=" * 80)
    print(f"QUERY: {query}")
    t0 = time.perf_counter()

    # 1. Parsed Intent
    intent = parse_query(query)
    intent_summary = {
        "category": intent.category,
        "subcategory": intent.subcategory,
        "product_type": intent.product_type,
        "gender": intent.gender,
        "age_min": intent.age_min,
        "age_max": intent.age_max,
        "budget_min": intent.budget_min,
        "budget_max": intent.budget_max,
        "currency": intent.currency,
        "brand": intent.brand,
        "color": intent.color,
        "material": intent.material,
        "network": intent.network,
        "clean_query": intent.clean_query,
        "constraints": intent.constraints,
    }
    print(f"→ PARSED INTENT: {json.dumps(intent_summary, indent=2)}")
    print(f"→ GENERATED STORE QUERIES: {intent.generated_store_queries}")

    # 2. Run through actual SearchRouter
    try:
        response = await search_router.route_and_search(
            query=query,
            use_cache=False,
        )
        total_time_ms = round((time.perf_counter() - t0) * 1000, 1)

        # Inspect results
        stores_searched = response.sources_checked
        products_found = response.total_matches
        final_products = response.products or []

        print(f"→ STORES SEARCHED: {stores_searched} stores (successful: {response.sources_successful})")
        print(f"→ PRODUCTS FOUND (Post-filter): {products_found}")
        print(f"→ FINAL PRODUCTS (Top up to 3):")
        for i, p in enumerate(final_products[:3], 1):
            p_price = getattr(p, "price", None) or getattr(p, "best_price", None)
            p_store = getattr(p, "store", None) or (p.all_store_offers[0].store if p.all_store_offers else "unknown")
            print(f"   [{i}] {p.title[:65]} | Price: Rs {p_price} | Store: {p_store} | DealScore: {p.deal_score}")
        print(f"→ TOTAL TIME: {total_time_ms} ms")
    except Exception as e:
        total_time_ms = round((time.perf_counter() - t0) * 1000, 1)
        print(f"→ ERROR: {e}")
        print(f"→ TOTAL TIME: {total_time_ms} ms")

    print("=" * 80 + "\n")


async def main():
    print("\nStarting Phase 22 Real Backend Search Verification...\n")
    for q in QUERIES:
        await run_one(q)


if __name__ == "__main__":
    asyncio.run(main())
