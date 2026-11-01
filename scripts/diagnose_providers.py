"""
DealFinder Provider Diagnostic Tool
Tests real provider connectivity, response time, HTTP status, and extracted product count.
Non-AI, deterministic search provider diagnostic.
"""
import asyncio
import os
import sys
import time

# Ensure backend app is on sys.path
backend_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

from app.adapters.scrapers.amazon_in import AmazonInAdapter
from app.adapters.scrapers.flipkart import FlipkartAdapter
from app.adapters.scrapers.tatacliq import TataCliqAdapter
from app.adapters.scrapers.croma import CromaAdapter
from app.services import circuit_breaker
from app.models import StoreStatus


async def test_provider(adapter, query: str):
    store_id = adapter.store_id
    store_name = adapter.store_name
    cb_state = circuit_breaker.get_circuit_state(store_id)
    print(f"\n--- Testing Provider: {store_name} ({store_id}) ---")
    print(f"  Circuit Breaker State: {cb_state}")
    print(f"  Query: '{query}'")

    t0 = time.perf_counter()
    try:
        res = await asyncio.wait_for(adapter.search(query), timeout=15.0)
        elapsed_ms = int((time.perf_counter() - t0) * 1000.0)
        status_name = res.status.value if hasattr(res.status, "value") else str(res.status)
        offers_count = len(res.offers)

        print(f"  Status: {status_name}")
        print(f"  Response Time: {elapsed_ms} ms")
        print(f"  Products Extracted: {offers_count}")
        if res.error_message:
            print(f"  Error / Note: {res.error_message}")

        if offers_count > 0:
            sample = res.offers[0]
            print(f"  Sample Product: {sample.source_title[:65]}...")
            print(f"  Sample Price: INR {sample.raw_price} | URL: {sample.url[:70]}...")

        return {
            "store_id": store_id,
            "store_name": store_name,
            "status": status_name,
            "time_ms": elapsed_ms,
            "offers_count": offers_count,
            "cb_state": cb_state,
            "error": res.error_message,
        }
    except asyncio.TimeoutError:
        elapsed_ms = int((time.perf_counter() - t0) * 1000.0)
        print(f"  Status: TIMEOUT (exceeded 15s)")
        print(f"  Response Time: {elapsed_ms} ms")
        return {
            "store_id": store_id,
            "store_name": store_name,
            "status": "TIMEOUT",
            "time_ms": elapsed_ms,
            "offers_count": 0,
            "cb_state": cb_state,
            "error": "Timeout after 15s",
        }
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000.0)
        print(f"  Status: ERROR ({exc})")
        print(f"  Response Time: {elapsed_ms} ms")
        return {
            "store_id": store_id,
            "store_name": store_name,
            "status": "ERROR",
            "time_ms": elapsed_ms,
            "offers_count": 0,
            "cb_state": cb_state,
            "error": str(exc),
        }


async def main():
    query = sys.argv[1] if len(sys.argv) > 1 else "bluetooth keyboard"
    print(f"===========================================================")
    print(f"DealFinder Retailer Scraper Live Diagnostic Suite")
    print(f"Query: '{query}'")
    print(f"===========================================================")

    adapters = [
        AmazonInAdapter(),
        FlipkartAdapter(),
        TataCliqAdapter(),
        CromaAdapter(),
    ]

    results = []
    for a in adapters:
        res = await test_provider(a, query)
        results.append(res)

    print("\n" + "=" * 65)
    print("DIAGNOSTIC SUMMARY TABLE")
    print("=" * 65)
    print(f"{'Provider':<16} | {'Status':<12} | {'Time (ms)':<10} | {'Products':<9} | {'CB State'}")
    print("-" * 65)
    for r in results:
        print(f"{r['store_name']:<16} | {r['status']:<12} | {r['time_ms']:<10} | {r['offers_count']:<9} | {r['cb_state']}")
    print("=" * 65)


if __name__ == "__main__":
    asyncio.run(main())

