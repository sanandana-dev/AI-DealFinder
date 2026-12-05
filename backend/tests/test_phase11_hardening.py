from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.scrapers.base_scraper import looks_blocked
from app.db_pg import Base
from app.search.db_search import DbSearchService, DiscoveryCoordinator
from app.workers.domain_limiter import DomainLimitConfig, DomainRateLimiter
from app.workers.domain_pause import DomainPauseManager
from app.workers.http_worker import run_http_fetch_job


async def _start_fake_store_server():
    """Minimal asyncio HTTP server returning 429, 403, CAPTCHA, slow timeout, and malformed HTML."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        raw_req = await reader.read(2048)
        req_line = raw_req.decode("utf-8", errors="ignore").splitlines()[0] if raw_req else ""
        path = req_line.split(" ")[1] if len(req_line.split(" ")) > 1 else "/"

        if path == "/429":
            body = "Too Many Requests"
            resp = (
                "HTTP/1.1 429 Too Many Requests\r\n"
                "Retry-After: 2\r\n"
                f"Content-Length: {len(body)}\r\n\r\n{body}"
            )
        elif path == "/403":
            body = "Forbidden"
            resp = f"HTTP/1.1 403 Forbidden\r\nContent-Length: {len(body)}\r\n\r\n{body}"
        elif path == "/captcha":
            body = "<html><body>Please verify you are human (CAPTCHA)</body></html>"
            resp = f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n{body}"
        elif path == "/malformed":
            body = "<html><div><span>broken"
            resp = f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n{body}"
        else:
            body = "<html><body><h1>OK</h1></body></html>"
            resp = f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n{body}"

        writer.write(resp.encode("utf-8"))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port


@pytest.mark.asyncio
async def test_failure_injection_against_fake_store_server():
    server, port = await _start_fake_store_server()
    base = f"http://127.0.0.1:{port}"
    limiter = DomainRateLimiter(
        default_config=DomainLimitConfig(max_concurrency=2, min_interval_seconds=0.01, jitter_ratio=0.0, daily_budget=100)
    )
    ctx = {"job_id": "test-job", "job_try": 1, "limiter": limiter}

    try:
        # 1. 429 with Retry-After -> schedules retry honoring >=2s
        r429 = await run_http_fetch_job(ctx, url=f"{base}/429", store_id="test_store")
        assert r429["status"] == "retry_scheduled"
        assert r429["http_status"] == 429
        assert r429["wait_seconds"] >= 2.0

        # 2. 403 Forbidden -> never retries immediately (wait past 100ms limiter floor)
        await asyncio.sleep(0.12)
        r403 = await run_http_fetch_job(ctx, url=f"{base}/403", store_id="test_store")
        assert r403["status"] == "blocked_or_failed"
        assert r403["http_status"] == 403

        # 3. CAPTCHA HTML -> detected by looks_blocked
        await asyncio.sleep(0.12)
        rcap = await run_http_fetch_job(ctx, url=f"{base}/captcha", store_id="test_store")
        assert rcap["status"] == "ok"
        assert looks_blocked(rcap["html"]) is True

        # 4. Malformed HTML -> returned safely without crashing
        await asyncio.sleep(0.12)
        rmal = await run_http_fetch_job(ctx, url=f"{base}/malformed", store_id="test_store")
        assert rmal["status"] == "ok"
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_load_100_concurrent_identical_searches_create_one_task(tmp_path: Path):
    db_file = tmp_path / "load100.sqlite"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    coord = DiscoveryCoordinator()
    svc = DbSearchService(coordinator=coord)

    async def _one():
        async with factory() as s:
            _, task, _ = await svc.search(s, "Sony Bravia 55 OLED Load Test")
            return task.id if task else None

    ids = await asyncio.gather(*(_one() for _ in range(100)))
    assert len(set(ids)) == 1
    assert next(iter(ids)) is not None
    await engine.dispose()
