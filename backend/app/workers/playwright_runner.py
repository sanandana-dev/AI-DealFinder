"""
Tier 3 Deterministic Playwright Runner.

- Reuses a single browser context per worker.
- Blocks unnecessary heavy resources (fonts, media, stylesheets) to reduce load.
- Enforces explicit timeouts and honest User-Agent (no fingerprint spoofing).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..config import settings


@dataclass
class PlaywrightFetchResult:
    url: str
    final_url: str
    http_status: Optional[int]
    html: str
    timed_out: bool = False
    error: Optional[str] = None


class DeterministicPlaywrightRunner:
    def __init__(self, timeout_ms: int = 15_000) -> None:
        self.timeout_ms = timeout_ms
        self._playwright = None
        self._browser = None
        self._context = None

    async def start(self) -> None:
        if self._context is not None:
            return
        from playwright.async_api import async_playwright

        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(headless=True)
        self._context = await self._browser.new_context(user_agent=settings.scraper_user_agent)

        async def _block_heavy_resources(route) -> None:
            if route.request.resource_type in ("font", "media"):
                await route.abort()
            else:
                await route.continue_()

        await self._context.route("**/*", _block_heavy_resources)

    async def fetch_html(self, url: str, wait_selector: Optional[str] = None) -> PlaywrightFetchResult:
        await self.start()
        assert self._context is not None
        page = await self._context.new_page()
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            if wait_selector:
                await page.wait_for_selector(wait_selector, timeout=min(5000, self.timeout_ms))
            html = await page.content()
            return PlaywrightFetchResult(
                url=url,
                final_url=page.url,
                http_status=resp.status if resp else None,
                html=html,
            )
        except Exception as exc:
            is_to = "timeout" in str(exc).lower()
            return PlaywrightFetchResult(
                url=url,
                final_url=url,
                http_status=408 if is_to else None,
                html="",
                timed_out=is_to,
                error=str(exc),
            )
        finally:
            await page.close()

    async def close(self) -> None:
        if self._context is not None:
            await self._context.close()
            self._context = None
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None
