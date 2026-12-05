# DealFinder Architecture

## Overview

DealFinder is a **DB-first, worker-backed** Indian ecommerce price-comparison and deal-discovery platform. User requests **never** trigger unbounded live scraping; instead, FastAPI queries PostgreSQL and coalesces cache misses into shared Redis discovery tasks executed by rate-limited workers.

```mermaid
flowchart LR
    U[Browser / Website] -->|HTTP| API[FastAPI API]
    API -->|SQL| PG[(PostgreSQL)]
    API -->|SET NX / Enqueue| RD[(Redis)]
    RD --> W1[worker-http<br/>Tier 1 & 2]
    RD --> W2[worker-playwright<br/>Tier 3 JS]
    RD --> W3[worker-browser-use<br/>Tier 4 AI]
    SCH[scheduler] -->|Periodic Refresh| RD
    W1 & W2 & W3 -->|Validated Observations| PG
    BOT[Telegram Bot] -->|Read Only + Enqueue| PG
    BOT -->|Discovery Task| RD
```

## Key Guarantees
1. **No live scraping in HTTP handlers or Telegram bot:** `/api/v1/search` queries PostgreSQL and joins/creates a `DiscoveryTask` on misses.
2. **Per-domain rate limiting & escalating pause:** Redis Lua limiters enforce `max_concurrency`, `min_interval_seconds` + jitter, and `daily_budget`. Repeated `403`/`429`/CAPTCHA responses pause the domain (`15m → 1h → 6h → 24h`) with `HALF_OPEN` single-probe recovery.
3. **Same-listing price history:** `PriceObservation` rows are append-only per `listing_id` and scrape run; verified discounts require `>= 7` distinct observed days and `>= 5` observations.
4. **Tiered data collection:** Tier 1 official/affiliate feeds → Tier 2 plain `httpx` + JSON-LD → Tier 3 deterministic Playwright → Tier 4 isolated `BrowserAgentRunner` with DOM price validation.
5. **Observability:** Structured JSON worker logs, Prometheus `/metrics`, and key-protected `/api/v1/admin/*` endpoints.

## Running Locally
```powershell
# 1. Start PostgreSQL and Redis
docker compose up -d postgres redis

# 2. Apply Alembic migrations
cd backend
.venv\Scripts\alembic.exe upgrade head

# 3. Start API & Workers
.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
.venv\Scripts\arq.exe app.workers.http_worker.WorkerSettings

# 4. Run Frontend Web Dev Server
cd ..\frontend-web
npm run dev
```
