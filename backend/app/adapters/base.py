"""
Contract every store adapter must satisfy.

A production adapter (real httpx/Playwright crawler against an actual store)
and the MockStoreAdapter used in this demo are interchangeable from the
orchestrator's point of view — both just implement `search()`.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import ScrapeResult


class BaseStoreAdapter(ABC):
    store_id: str
    store_name: str

    @abstractmethod
    async def search(self, query: str, max_results: int = 5) -> ScrapeResult:
        """Run a search against the store and return raw offers.

        Must NEVER raise for ordinary failure modes (rate limiting, no
        results, parser errors) — those are reported via ScrapeResult.status
        so one store's failure can't break the others. Only raise for
        programming errors.
        """
        raise NotImplementedError
