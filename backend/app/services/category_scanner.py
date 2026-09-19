"""
Category-aware proactive deal discovery.
Instead of only searching WATCHED_QUERIES, sweeps the entire
category matrix on every scan cycle.
Architecture:
  - Load category_matrix.json
  - For each category, pick one query to run this cycle (rotating)
  - Run that query through all available adapters
  - Tag results with the category
  - Merge with existing scan pipeline
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Dict, List

from ..config import settings
from ..models import VariantResult
from ..orchestrator import run_search

logger = logging.getLogger("dealfinder.category_scanner")

MATRIX_PATH = Path(__file__).parent.parent / "category_matrix.json"
_query_rotation: Dict[str, int] = {}  # category_slug -> next_query_index


def load_category_matrix() -> dict:
    with open(MATRIX_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def next_query_for_category(slug: str, queries: List[str]) -> str:
    """Rotate through queries for this category on each cycle."""
    idx = _query_rotation.get(slug, 0)
    query = queries[idx % len(queries)]
    _query_rotation[slug] = (idx + 1) % len(queries)
    return query


async def scan_all_categories(adapters: list) -> Dict[str, List[VariantResult]]:
    """
    Runs one query per category through all available adapters.
    Returns {category_slug: [VariantResult, ...]}.
    
    Uses a semaphore to limit concurrent requests.
    """
    matrix = load_category_matrix()
    sem = asyncio.Semaphore(settings.max_concurrent_adapter_requests)
    results_by_category: Dict[str, List[VariantResult]] = {}

    async def scan_category(slug: str, category_data: dict) -> None:
        queries = category_data.get("queries", [])
        if not queries:
            return
        query = next_query_for_category(slug, queries)
        try:
            async with sem:
                from ..services.circuit_breaker import is_adapter_available
                from .scheduler import persist_scanned_deals
                from .. import db

                available_adapters = [a for a in adapters if is_adapter_available(a.store_id)]
                if not available_adapters:
                    logger.warning("[DISCOVERY] All adapters paused for category %s", slug)
                    return

                logger.info("[DISCOVERY] Scanning category '%s' with query '%s' across %d adapters", slug, query, len(available_adapters))
                response = await asyncio.wait_for(
                    run_search(query, available_adapters, use_cache=False),
                    timeout=20.0,
                )
                for r in response.results:
                    r.category = slug
                results_by_category[slug] = response.results

                # Incremental persistence: write immediately to DB so website sees new deals instantly!
                saved = persist_scanned_deals(response.results)
                cnt = db.count_deals(category=slug)
                db.update_category_deal_count(slug, cnt)
                logger.info("[DISCOVERY] Category '%s' complete: %d matches, %d saved, total in DB: %d", slug, len(response.results), saved, cnt)
        except asyncio.TimeoutError:
            logger.warning("[DISCOVERY] Category '%s' scan timed out after 20s (query=%r) — isolated", slug, query)
        except Exception:
            logger.exception("[DISCOVERY] Category scan failed for %s (query=%r)", slug, query)

    tasks = [scan_category(slug, data) for slug, data in matrix.items()]
    await asyncio.gather(*tasks)
    return results_by_category
