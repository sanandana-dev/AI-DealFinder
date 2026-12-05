# DealFinder — a search engine for genuinely-verified deals

Search in plain language ("gaming laptop RTX 4050 under 60000") and get back
products matched *exactly* across Indian ecommerce stores, priced honestly,
and scored on whether the deal is actually good — not just cheap.

## Architecture & Documentation (Updated)

DealFinder uses a **DB-first, worker-backed** architecture (`PostgreSQL` + `Redis` + `arq` workers + `Vite/React/TypeScript` web frontend):
- **Architecture:** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Operations & Runbook:** [docs/OPERATIONS.md](docs/OPERATIONS.md)
- **Data Sources & Compliance:** [docs/SOURCES.md](docs/SOURCES.md)
- **Rebuild Plan:** [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md)

Quick start:
```powershell
docker compose up -d postgres redis
cd backend
.venv\Scripts\alembic.exe upgrade head
.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

## Legacy Notes (Original Prototype Context)

The original prototype ran locally with zero paid dependencies:
- **Core engine (`app/`):** query parser, attribute normalizer, variant-matching engine, fake-discount detector, confidence/deal-scoring engine, and FastAPI service (`60` offline unit/integration tests verified across Phases 1–11 + core modules; see `backend/tests/`).
- **The store adapters (`app/adapters/mock_store.py`) return fixture data**
  from a small synthetic catalog (`app/adapters/mock_catalog.py`), not a
  live crawl. Store names ("TechBazaar", "ClickMart", "ShopNova") are
  intentionally fictional so this is never mistaken for real scraped prices.
- The **adapter interface (`app/adapters/base.py`) is the seam**: a real
  adapter for an actual store just needs to implement `async def
  search(query, max_results) -> ScrapeResult` using httpx/BeautifulSoup (or
  Playwright as a last resort for JS-rendered pages) and return the same
  `RawOffer` shape. Nothing else in the pipeline — normalization, matching,
  scoring, the API, the frontend — needs to change.

If you deploy this somewhere with open network access, swapping in real
adapters is the only remaining step to make it a live product.

## Why it's built this way (mapping back to the requirements)

| Requirement | Where it lives |
|---|---|
| Understand natural-language queries | `app/query_parser.py` — regex/keyword based, deterministic and auditable (no LLM call needed, though one could be layered on top for messier queries) |
| Never confuse variants (128GB ≠ 256GB, RTX 4050 ≠ RTX 4060) | `app/normalize.py` (canonicalizes attributes) + `app/matching.py` (`specs_conflict()` is a hard veto before any fuzzy match runs) |
| Deterministic-first matching, fuzzy as fallback | `app/matching.py::match_score()` — GTIN match → exact attribute agreement → RapidFuzz token-sort → reject |
| Real price vs list price vs genuine discount | `app/scoring.py::detect_fake_discount()` |
| Price history / typical price / recent low | `app/pricing.py::compute_history_stats()`, persisted via `app/db.py` |
| Confidence, never faked certainty | `app/scoring.py::compute_confidence()` — freshness × extraction method × match quality × source status; verdicts are capped when history is missing (see `compute_deal_score`) |
| Best deal ≠ cheapest | `app/orchestrator.py::_pick_best_offer()` ranks by (in-stock, confidence, deal score) before price |
| Store comparison table | `GET /api/v1/products/{variant_key}/offers` |
| Freshness shown, not hidden | every offer carries `checked_at`; the frontend renders "checked N minutes ago" |
| ₹0 to build/run | SQLite, FastAPI, RapidFuzz, plain HTML/JS — no paid service anywhere |

## Project layout

```
backend/
  app/
    main.py            FastAPI app + routes
    orchestrator.py     the actual SEARCH -> COMPARE -> VERIFY -> RANK pipeline
    query_parser.py      natural-language -> structured intent
    normalize.py         attribute canonicalization rules
    matching.py           variant clustering with strict guardrails
    pricing.py             price history statistics
    scoring.py               fake-discount detection, confidence, deal score
    db.py                     SQLite persistence (history + search cache)
    models.py                  shared Pydantic contracts for the whole pipeline
    adapters/
      base.py                   the contract every store adapter must satisfy
      mock_store.py               demo adapter (swap this for a real one)
      mock_catalog.py               synthetic fixture data + seeded price history
  tests/                            27 tests covering guardrails, scoring, and the full API
frontend/
  index.html                         the search UI (vanilla HTML/CSS/JS, no build step)
```

## Running it

```bash
cd backend
pip install -r requirements.txt

# Development (with auto-reload):
python -m uvicorn app.main:app --reload --port 8000

# Production (persistent process running API & integrated hourly scheduler):
python -m uvicorn app.main:app --port 8000
```

Then open `http://localhost:8000/` — the frontend is served by the same
process. Try the example queries on the page, or hit the API directly:

```bash
curl "http://localhost:8000/api/v1/search?q=iPhone%2016%20128GB"
curl "http://localhost:8000/api/v1/search?q=gaming%20laptop%20RTX%204050%20under%2060000"
```

Run the test suite:

```bash
cd backend
python -m pytest tests/ -v
```

## What the demo catalog demonstrates

The fixture data was deliberately built to exercise every accuracy claim in
the spec, not just show happy-path results:

- **iPhone 16 128GB vs 256GB** — sold at 3 and 2 stores respectively, same
  brand/model text, only the storage differs. They must never merge (and a
  test asserts this).
- **RTX 4050 vs RTX 4060 laptop** — same brand and near-identical title,
  different GPU. Must never merge.
- **SoundMax H200 headphones** — advertised as "55% off MRP", but the
  current price is actually *above* its recent 30-day average → the
  fake-discount detector flags it, matching the spec's worked example
  almost exactly.
- **Samsung 55" TV** — a "new" listing with no established price history →
  the system reports `INSUFFICIENT_DATA` rather than inventing a verdict.

## Honest limitations of this MVP

- Query understanding is rule-based, not ML. It handles the query shapes in
  the spec well but will miss more exotic phrasing. The `ParsedIntent`
  contract is designed so a local LLM (e.g. Ollama) could be added as an
  optional second pass without changing anything downstream.
- The variant matcher's fuzzy-match fallback (RapidFuzz token-sort) is
  simple string similarity; a production system would add a semantic
  embedding fallback (sentence-transformers) for borderline cases, exactly
  as sketched in `matching.py`'s comments — that fallback is stubbed but not
  implemented here.
- The in-memory `_last_results_index` in `main.py` (backing the
  `/products/{id}` detail endpoints) only remembers the *last* search per
  process — fine for a single-user local demo, not for concurrent users.
  A real deployment persists `products`/`offers` tables directly instead.
- No rate limiting, retries, circuit breakers, or proxy rotation are
  implemented for the (currently mock) adapters — needed before pointing
  this at real stores at any volume.

## Telegram bot, real scrapers, and automated deal discovery

The project now includes an automated deal discovery engine backed by real scraper
adapters, scheduled interval-based scanning, honest discount verification, affiliate link
generation, and Telegram alert broadcasts.

### What's new

```
backend/app/
  config.py                     settings loaded from .env (pydantic-settings)
  db.py                          deals, scheduler_runs, seen_deals, price_history, search_cache
  models.py                      DealRecord, SchedulerStatus, VerifiedDiscount, ScoredOffer contracts
  adapters/scrapers/
    base_scraper.py               single honest fetch, UA rotation, jittered delay, TTL cache
    price_utils.py                 price/discount string parsing
    amazon_in.py                     real amazon.in search scraper
    flipkart.py                       real flipkart.com search scraper
    deal_feed.py                       DesiDime RSS deal-feed adapter
    ddg_fallback.py                     DuckDuckGo web-search fallback (no API key)
  bot/
    formatting.py                 format_alert_card (Displayed vs Verified discounts), format_deal_card
    keyboards.py                    inline "View Deal" buttons
    handlers.py                       /start, /help, /search, /subscribe, free-text search
    main.py                             bot entrypoint (`python -m app.bot.main`)
  services/
    affiliate.py                  Amazon Associates ?tag= generator & Flipkart stub
    broadcast.py                  alert-threshold filtering, meaningful price drop dedup
    scheduler.py                    APScheduler interval deal scan (IntervalTrigger), structured run logging
```

### Core Architecture Highlights

1. **Interval-Based Recurring Scans**:
   Configured via `DEAL_SCAN_INTERVAL_MINUTES` (default: 60 minutes). Uses APScheduler's
   `IntervalTrigger` with `max_instances=1` and `coalesce=True` to guarantee that slow scans
   never overlap.

2. **Displayed vs. Verified Discount**:
   Retailers frequently inflate MRPs to show misleading 70-90% discounts. DealFinder
   separates:
   - **Displayed Discount**: Advertised % drop relative to MRP on the storefront.
   - **Verified Discount**: Measured strictly against historical benchmarks (the previous 90-day
     low when available, or 30-day average price). Returns `None` ("Not enough data yet") when
     historical observations are insufficient, rather than inventing false certainty.

3. **Discount Tier Classification**:
   Deals are categorized into distinct discovery buckets: `65-69`, `70-79`, `80-89`,
   `90-94`, `95-98`, and `99+`%.

4. **Smarter Duplicate Prevention (`deals` Table)**:
   Deal identity is tracked per `(variant_key, store_id)`. Subsequent scans update the
   product price and timestamp, but **do not re-alert** Telegram subscribers unless there
   is a meaningful price drop (configurable via `DEDUP_PRICE_CHANGE_THRESHOLD_PCT`, default 3.0%).

5. **Affiliate Link Engine (`services/affiliate.py`)**:
   Generates affiliate links strictly using documented store mechanisms (e.g. Amazon
   Associates `?tag=` parameter). If no credentials are configured, or for stores without a
   verified program integration (e.g. Flipkart), the system cleanly falls back to the direct
   product URL with `has_affiliate_link=False`—never fabricating fake or broken links.

6. **Scheduler Status & Monitoring (`GET /api/v1/scheduler/status`)**:
   Every scan cycle records structured metrics to SQLite (`scheduler_runs` table). The API
   reports scan cadence, last run status, stores checked/successful/failed/rate-limited,
   deals found, qualified deals, and telegram messages sent. The frontend includes a live
   status pill polling this endpoint.

## Architecture & Autonomous Deal Engine

DealFinder is a production-grade autonomous e-commerce deal discovery engine that continuously monitors major Indian storefronts (Amazon.in, Flipkart, Croma, Reliance Digital, Tata CLiQ, Snapdeal) and community deal feeds.

### Core Pipeline:
`DISCOVER → FETCH → NORMALIZE → DEDUPLICATE → VALIDATE → PRICE_HISTORY → DISCOUNT_CALC → FAKE_DISCOUNT_DETECT → DEAL_SCORE_V2 → STORE → PUBLISH → TELEGRAM`

### Key Highlights:
1. **Hourly Proactive Category Sweep**:
   - Sweeps 20+ distinct categories from `category_matrix.json` (smartphones, laptops, electronics, gaming, kitchen, fitness, etc.) using query rotation.
   - Semaphore-controlled concurrency (`MAX_CONCURRENT_ADAPTER_REQUESTS=4`) to prevent local rate limiting.

2. **Store Circuit Breakers (`services/circuit_breaker.py`)**:
   - Tracks consecutive adapter failures in SQLite (`source_health` table).
   - If an adapter fails 3 consecutive times, it is placed in `OPEN` (paused) state for a 5-minute cooldown.
   - Automatically transitions to `HALF_OPEN` and tests recovery once cooldown expires.

3. **Multi-Store Adapters (`adapters/scrapers/`)**:
   - `AmazonInAdapter`: Real CSS scraper with canonical `/dp/{ASIN}` URL normalization.
   - `FlipkartAdapter`: Heuristic-based container parser with stable link fragment extraction.
   - `CromaAdapter`: Pure parse function for Croma search cards and price elements.
   - `RelianceDigitalAdapter`: Pure parse function for Reliance Digital product cards and pricing.
   - `TataCliqAdapter`: JSON-LD schema.org structured data extraction with CSS fallback.
   - `SnapdealAdapter`: CSS selector parser for Snapdeal deals and ratings.
   - `DealFeedAdapter`: DesiDime RSS/HTML feed scraper.
   - `DuckDuckGoFallbackAdapter`: Zero-cost last-resort web fallback.

4. **Scoring v2 & Price Prediction**:
   - `compute_deal_score_v2()`: Combines price competitiveness (30%), 90d historical position (20%), availability (15%), match confidence (10%), freshness (10%), price drop velocity (10%), and seller reliability (5%).
   - `predict_price_direction()`: Linear regression over 30-day observations returning `BUY_NOW`, `WAIT`, `AVOID`, or `INSUFFICIENT_DATA` with mandatory statistical disclaimer.

5. **Persistent Catalog Schema**:
   - `products`: Survives restarts with canonical title, brand, category, specs, and image.
   - `offers`: Per-store offers with prices, availability, and affiliate links.
   - `deals`: Scored deals with discount tiers and alert statuses.
   - `source_health`: Circuit breaker states and failure counters.
   - `categories`: Registry with deal counters.

---

## Environment Variables Reference

| Variable | Type | Default | Description |
|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | str | `""` | Telegram Bot API token from @BotFather |
| `TELEGRAM_CHAT_IDS` | str | `""` | Comma-separated chat/channel IDs for broadcasts |
| `ENABLE_WEB_SCHEDULER` | bool | `true` | Starts background deal scanner inside FastAPI web app |
| `DEAL_SCAN_INTERVAL_MINUTES` | int | `60` | Frequency of automated category sweeps (default 60 minutes) |
| `SEARCH_CACHE_TTL_MINUTES` | int | `60` | TTL for search results cache |
| `CATEGORY_MATRIX_PATH` | str | `app/category_matrix.json` | Path to JSON category registry |
| `QUERIES_PER_CATEGORY_PER_CYCLE` | int | `1` | Rotated queries per category cycle |
| `MAX_CONCURRENT_ADAPTER_REQUESTS` | int | `4` | Concurrency semaphore limit |
| `CIRCUIT_BREAKER_FAILURE_THRESHOLD` | int | `3` | Consecutive failures before store is paused |
| `CIRCUIT_BREAKER_COOLDOWN_MINUTES` | int | `5` | Minutes to pause failing store |
| `MIN_DISCOUNT_PCT_FOR_ALERT` | float | `30.0` | Minimum discount % required for Telegram alerts |
| `MIN_DEAL_SCORE_FOR_ALERT` | float | `80.0` | Minimum deal score (0-100) required for Telegram alerts |
| `DEDUP_PRICE_CHANGE_THRESHOLD_PCT` | float | `3.0` | Price drop % to re-alert existing deal |
| `CROMA_ENABLED` | bool | `true` | Enable Croma scraper adapter |
| `RELIANCE_DIGITAL_ENABLED` | bool | `true` | Enable Reliance Digital scraper adapter |
| `TATACLIQ_ENABLED` | bool | `true` | Enable Tata CLiQ scraper adapter |
| `SNAPDEAL_ENABLED` | bool | `true` | Enable Snapdeal scraper adapter |
| `AMAZON_ASSOCIATE_TAG` | str | `""` | Amazon Associates tag for ?tag= affiliate links |
| `ADMIN_API_KEY` | str | `""` | Optional key to protect /admin endpoints |

---

## Setup & Running

```bash
cd backend
python -m venv .venv
# On Windows:
.venv\Scripts\activate
# On macOS/Linux:
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
# Edit .env with your Telegram bot token or store credentials
```

### Starting the Application:

**Process 1: FastAPI Web Service & SPA Frontend (Includes Integrated Hourly Background Scheduler)**
```bash
python -m uvicorn app.main:app --port 8000
```
Open `http://localhost:8000/` in your browser to access the modern dark-mode DealFinder SPA. The web service autonomously runs the background deal discovery sweep every 60 minutes via its integrated lifespan manager—independent of whether any browser is open or whether the Telegram bot is active.

**Process 2 (Optional): Dedicated Telegram Bot**
```bash
python -m app.bot.main
```
If `TELEGRAM_BOT_TOKEN` is configured, running the bot provides interactive Telegram commands (`/search`, `/deals`, `/deal`) and real-time deal alerts. A distributed database lease (`scheduler_lease`) guarantees that the web service and Telegram bot never run duplicate or conflicting sweeps.

---

## API Reference

### Deals Browsing
- `GET /api/v1/deals` — Paginated live deals (`page`, `per_page`, `category`, `min_discount`, `min_score`, `sort_by`, `verified_only`)
- `GET /api/v1/deals/{deal_id}` — Single deal detail
- `GET /api/v1/deals/trending` — Top deals by score
- `GET /api/v1/deals/latest` — Chronological feed of recent deals
- `GET /api/v1/deals/big-discounts?min_discount=50` — Deals with 50%+ verified discounts
- `GET /api/v1/deals/ending-soon` — Deals nearing expiration

### Categories
- `GET /api/v1/categories` — List all 20+ categories with icons and deal counts
- `GET /api/v1/categories/{slug}/deals` — Deals filtered by category slug

### Products & Offers
- `GET /api/v1/products/{product_id}` — Persistent product record
- `GET /api/v1/products/{product_id}/history` — Price observations, 30d/90d stats & price prediction
- `GET /api/v1/products/{product_id}/offers` — Cross-store price comparison table

### Admin & Health
- `GET /api/v1/admin/dashboard` — Aggregated catalog, deal tier, and health stats
- `GET /api/v1/admin/source-health` — Circuit breaker status per store
- `GET /api/v1/admin/deals-today` — Deal tier breakdown for today
- `GET /api/v1/scheduler/status` — Cadence, last run, and execution statistics
- `GET /api/v1/health` — Service health check

---

## How to Add a New Store Adapter

1. Create `backend/app/adapters/scrapers/your_store.py`.
2. Inherit from `BaseStoreAdapter`:
   ```python
   class YourStoreAdapter(BaseStoreAdapter):
       store_id = "your_store"
       store_name = "Your Store"
   ```
3. Implement `parse_your_store_search_html(html: str) -> List[RawOffer]` as a pure function.
4. Implement `async def search(self, query: str, max_results: int = 5) -> ScrapeResult`:
   Use `await base_scraper.fetch_html(...)` to ensure polite delays, curl_cffi TLS impersonation, and caching.
5. Register the adapter in `backend/app/orchestrator.py::real_adapters()`.
6. Add unit test with HTML snippet in `backend/tests/test_new_adapters.py`.

---

## How to Add a New Category

1. Open `backend/app/category_matrix.json`.
2. Add a new key with `display_name`, `icon`, and list of `queries`:
   ```json
   "smart_watches": {
     "display_name": "Smart Watches",
     "icon": "⌚",
     "queries": ["Apple Watch deal", "Galaxy Watch discount", "smartwatch sale"]
   }
   ```
3. The scheduler will pick it up on the next cycle, seed the category registry, and rotate the queries automatically.

---

## Running Tests

```bash
cd backend
python -m pytest tests/ -m "not live" -v
```
All 127 offline unit and integration tests run without network access and complete in ~15 seconds.

---

## 90-Day Empirical Deal Score Engine

DealFinder replaces simplistic MSRP-based discount percentages with a statistically grounded, trailing 90-day empirical price distribution model.

### 1. Mathematical Architecture

The engine analyzes trailing 90-day price observations aggregated into daily floor prices:
$$P_{90d} = \{p_1, p_2, \dots, p_n\}$$

From this distribution, non-parametric order statistics are calculated:
- **Minimum** ($\min_{90d}$) and **Maximum** ($\max_{90d}$)
- **First Quartile** ($Q_1$, 25th percentile)
- **Median** ($Q_2$, 50th percentile)
- **Third Quartile** ($Q_3$, 75th percentile)
- **Interquartile Range** ($IQR = Q_3 - Q_1$)

#### Composite Deal Score Formula
$$S = \text{round}\Big(0.50 \cdot H(p) + 0.30 \cdot M(p) + 0.20 \cdot R(p)\Big) \in [0, 100]$$

#### Component 1: Historical Position Score $H(p)$ (50% Weight)
Evaluates where the current price sits relative to its own trailing 90-day typical pricing:
- If $p \le \text{median}_{90d}$:
  $$H(p) = 50 + 50 \cdot \left(\frac{\text{median}_{90d} - p}{\text{median}_{90d} - \min_{90d} + \epsilon}\right)^{0.85}$$
  *(Rewarding prices as they approach or breach historical lows)*
- If $p > \text{median}_{90d}$:
  $$H(p) = \max\left(0, 50 - 50 \cdot \left(\frac{p - \text{median}_{90d}}{Q_3 - \text{median}_{90d} + \epsilon}\right)\right)$$
  *(Penalizing prices above median, dropping to 0 at or above $Q_3$)*

#### Component 2: Cross-Store Competitiveness Score $M(p)$ (30% Weight)
Evaluates whether the price is competitive against verified, in-stock competitor listings for the exact same variant:
- Let $\text{marketMin}$ be the lowest verified in-stock competitor price.
- If $p \le \text{marketMin}$: $M(p) = 100$
- Otherwise:
  $$\text{premium} = \frac{p - \text{marketMin}}{\text{marketMin}}$$
  $$M(p) = \max\Big(0, 100 - (\text{premium} \cdot 100 \cdot 5)\Big)$$
- *If no verified competitor prices exist, cross-store comparison is not fabricated ($M(p) = 100$, $\text{marketMin} = \text{None}$).*

#### Component 3: Reference Price Integrity Score $R(p)$ (20% Weight)
Detects deceptive, artificially inflated retailer list prices (fake MSRPs):
$$\text{inflation} = \frac{\text{MSRP} - \text{median}_{90d}}{\text{median}_{90d}}$$
- If $\text{inflation} \le 10\%$: $R(p) = 100$
- If $10\% < \text{inflation} \le 60\%$: $R(p) = 100 - 100 \cdot \left(\frac{\text{inflation} - 0.10}{0.50}\right)$
- If $\text{inflation} > 60\%$: $R(p) = 10$ *(Severely penalized fake MSRP)*
- If no MSRP is advertised: $R(p) = 100$

### 2. Confidence Metric & Levels

Confidence reflects the statistical depth and breadth of observations:
$$C = \min\left(1.0, \sqrt{\frac{d}{90}}\right) \times \min\left(1.0, \frac{k}{3}\right)$$
where:
- $d$: number of unique active observation days within the trailing 90 days.
- $k$: number of distinct verified stores.

| Confidence Level | Confidence Score ($C$) |
|---|---|
| **HIGH** | $C \ge 0.75$ |
| **MEDIUM** | $0.50 \le C < 0.75$ |
| **LOW** | $0.25 \le C < 0.50$ |
| **NONE** | $C < 0.25$ |

### 3. Strict Insufficient Data Policy

To prevent deceptive or arbitrary recommendations:
- **Policy**: If $d < 14$ active observation days **OR** $C < 0.40$ confidence score:
  - Recommendation is strictly **`INSUFFICIENT_DATA`**.
  - `deal_score` is returned as `null` / `None` (the UI displays "Collecting History" / `X / 14 days`, **never a fake 50 score**).
  - No `BUY`, `WAIT`, or `AVOID` recommendation is ever issued without adequate statistical foundation.

### 4. Recommendation Verdict Thresholds

A single source of truth governs verdict transitions:

```python
DEAL_SCORE_BUY_THRESHOLD = 80
DEAL_SCORE_AVOID_THRESHOLD = 50
BUY_DISTANCE_FROM_MIN = 1.03  # currentPrice <= historicalMin90d * 1.03
MIN_OBSERVATION_DAYS = 14
MIN_CONFIDENCE_SCORE = 0.40
```

- **`BUY`**: `dealScore >= 80` **AND** `currentPrice <= historicalMin90d * 1.03` **AND** data confidence is sufficient.
- **`AVOID`**: `dealScore < 50` **OR** `currentPrice > Q3` (historically expensive).
- **`WAIT`**: Price is within the normal historical distribution but not near historical lows.
- **`INSUFFICIENT_DATA`**: Insufficient observations or low data confidence.

### 5. Product Identity & Safety Guardrails

Cross-store comparison strictly enforces identity verification across:
- Brand and Model
- Storage capacity (e.g. 128GB vs 256GB)
- RAM configuration (e.g. 8GB vs 16GB)
- Color, GPU, and Screen Size
- Product Condition (New vs Refurbished)

Mismatched variants are prohibited from cross-store comparison to prevent false bargains.

### 6. Disclaimer & Decision Support

> **IMPORTANT DISCLAIMER**
> The Deal Score and recommendations generated by this engine are **decision-support metrics** calculated strictly from trailing historical observations and cross-store data. They do **not** constitute financial advice or guarantees of future price trajectories.
> 
> Real-world accuracy depends on:
> - Freshness and cadence of retailer crawlers
> - Historical price archive completeness
> - Accuracy of retailer-reported stock states
> - Market inventory shifts and promotional coupon variations

---

## Production Architecture & Operational Guide

### 1. Process Separation & Scheduler Architecture

To prevent duplicate automated scans, database lock contention, and rate-limiting from e-commerce retailers, **only one process must own the automated scheduler**:

```
┌──────────────────────────────────────┐       ┌──────────────────────────────────────┐
│             FastAPI (API)            │       │         Worker (APScheduler)         │
│  - Web server & search orchestrator  │       │  - Dedicated background scanner      │
│  - Interactive Cache (15 min TTL)    │       │  - Scheduled Cache (2 min TTL)       │
│  - SCHEDULER_ENABLED=false           │       │  - SCHEDULER_ENABLED=true            │
└──────────────────┬───────────────────┘       └──────────────────┬───────────────────┘
                   │                                              │
                   └───────────────► SQLite / Postgres ◄──────────┘
                                     (Shared Database)
                                             ▲
                                             │
                               ┌─────────────┴────────────┐
                               │       Telegram Bot       │
                               │  - User commands / alerts│
                               │  - SCHEDULER_ENABLED=false│
                               └──────────────────────────┘
```

- **API Process (`uvicorn app.main:app`)**: Handles user queries, serves frontend, checks source health and prices. Does NOT run background scan loops.
- **Worker Process (`python -m app.worker`)**: Owns the 10-minute automated deal scanner, runs watched query discovery, detects Deal Radar events, and enqueues price alerts.
- **Bot Process (`python -m app.bot.main`)**: Telegram bot interface and broadcast publisher.

### 2. How to Run the 10-Minute Scanner

#### Option A: Local Development (Terminal)
In your first terminal (API):
```bash
cd backend
python -m uvicorn app.main:app --port 8000
```

In your second terminal (Worker):
```bash
cd backend
python -m app.worker
```

#### Option B: Docker Compose (Production)
```bash
docker compose up -d
```
This boots:
- `api` on `http://localhost:8000` (`SCHEDULER_ENABLED=false`)
- `worker` in the background (`SCHEDULER_ENABLED=true`)
- Persistent volume `dealfinder_data` mapped to `/app/backend/data`

### 3. How to Verify that the Scanner Actually Ran

1. **Check Worker Structured Logs**:
   The worker emits structured scan metrics on every cycle:
   ```text
   [SCAN START] run_id=a1b2c3d4 time=2026-09-21T21:40:00Z
   [STORE] amazon status=success duration=1.2s offers=8
   [STORE] flipkart status=success duration=0.9s offers=6
   [SCAN SUMMARY] run_id=a1b2c3d4 duration=8.4s stores_checked=4 stores_successful=4 offers=26 deals_found=4 alerts_sent=1
   ```

2. **Query the Scheduler Status API**:
   ```bash
   curl http://localhost:8000/api/v1/scheduler/status
   ```
   Inspect `last_run_time`, `next_run_time`, `last_run_status`, `state`, and `last_run_stats`.

3. **Query Retailer Scraper Health**:
   ```bash
   curl http://localhost:8000/api/v1/source-health
   ```
   Provides real-time health (`HEALTHY`, `DEGRADED`, `BLOCKED`, `DOWN`), success rates, latency, and parser status for each store.

4. **Inspect the Frontend Scanner Widget**:
   Click the **Live · Next in Xm** pill in the top navbar to open the real-time **System Telemetry & Scanner Status** modal displaying current store statuses, last scan timestamp, and qualified deal counts.

---

### 4. Separate Caching Policies

To ensure that the 10-minute scheduled scan does not repeatedly ingest stale HTML from 1-hour-old cache entries:
- **Interactive Search (`INTERACTIVE_CACHE_TTL_MINUTES=15`)**: Fast response times for interactive user searches.
- **Scheduled Scans (`SCHEDULED_CACHE_TTL_MINUTES=2`)**: When `ScrapeCachePolicy("scheduled")` is active, scraper caches expire in 2 minutes, forcing fresh retailer HTML extraction.

---

### 5. Deal Score vs. Price Forecast

- **Deal Score (Empirical)**: "How good is the current price compared with trustworthy historical and market data?"
  - Historical Position (50%), Cross-Store Competitiveness (30%), Reference Price Integrity (20%).
  - Requires $\ge 14$ observation days, otherwise `INSUFFICIENT_DATA`.
- **Price Forecast (Statistical Projection)**: "What price range might occur over 7–14 days based on recent volatility and distribution?"
  - Exposes `forecast_7d_low`, `forecast_7d_high`, `forecast_14d_low`, `forecast_14d_high`, `trend`, `volatility`, and `forecast_confidence`.
  - Available on `GET /api/v1/products/{variant_key}/history`.

---

### 6. Testing & Quality Assurance

Run all 214+ automated unit and integration tests:
```bash
cd backend
python -m pytest tests/ -m "not live" -q
```
Test suite validates:
- Scheduler single ownership and worker execution
- Dual cache TTL isolation
- Scraper error classification (success, captcha, blocked, parser_error, timeout)
- Strict spec matching (128GB vs 256GB, 8GB vs 16GB, RTX 4050 vs 4060, generations, bundles)
- Price history statistical calculations (median, min, Q1, Q3, volatility)
- Tracking deduplication & cooldowns
- Deal Radar event detection
- Auth session expiry and logout

---

### Troubleshooting: database is locked

If startup fails with `sqlite3.OperationalError: database is locked`:

- Run only one scheduler writer at a time; start the API first, then the bot.
- With `--reload`, make sure old python processes are gone before restarting (PowerShell: `Get-Process python`).
- Keep the project outside synced/scanned folders such as Downloads or OneDrive.
- Stale `dealfinder.db-wal` / `dealfinder.db-shm` files can be deleted ONLY when every DealFinder process is stopped.

---

## 7. Deal Investigation & Deep Intelligence

The Deal Investigation subsystem turns DealFinder into an autonomous product evaluation engine. When a shopper pastes a product link from an e-commerce store, the system inspects the listing, extracts observed product attributes, searches alternative stores concurrently for the exact same item, analyzes empirical day-aggregated price history, flags unusual MRP/discount patterns using strictly neutral language, and computes an auditable Deal Score with Buy/Wait/Avoid purchase guidance.

### Architecture & Pipeline Flow

```
User pastes URL
   │
   ▼
[URL Resolver & SSRF Shield]
   │  - Strict allowlist: amazon.in, flipkart.com, croma.com
   │  - Short-link resolution: max 4 manual hops, no auto-redirects
   │  - Rejects private IPs, localhost, non-standard ports, userinfo
   │  - Canonicalizes & extracts native product IDs (ASIN, PID, Croma ID)
   │  - Rejects Myntra/Ajio/Meesho with explicit "store_not_supported_yet"
   │
   ▼
[Source Product PDP Extraction]
   │  - JSON-LD + OpenGraph + scoped Buy-Box selectors
   │  - Fallback to store search matching native product ID if PDP is blocked
   │  - Zero fabricated fields (unobserved fields remain null with UNAVAILABLE provenance)
   │
   ├──▶ [Concurrent Cross-Store Search] (asyncio.gather across other stores)
   │       - Query built from brand + model + core specs (storage, RAM, CPU)
   │       - Strict Accessory Guard (filters cases, covers, cables, 35%-300% price ratio)
   │       - Classifies into SAME (≥ 0.85), SIMILAR (0.75-0.85), or NONE
   │
   ├──▶ [Empirical Calendar-Day History] (`price_daily` table)
   │       - Calendar days in Asia/Kolkata timezone (no distortion from scan bursts)
   │       - Windows: 7, 30, 90, 180 days with min/avg/max and linear slope trend
   │       - Per-store scope with fallback to cross-store market low
   │
   ├──▶ [Neutral MRP & Discount Intelligence]
   │       - Evidence-based anomaly detection comparing against observed history
   │       - Zero accusatory words (banned: fake, scam, dishonest, fraud, misleading)
   │       - Identifies MRP_INCREASE, DISCOUNT_UNUSUALLY_HIGH, PRICE_NEAR_NORMAL
   │
   ▼
[Deterministic Canonical Deal Score]
   │  - Pure function, component breakdown, missing components excluded & renormalized
   │
   ▼
[Strict Precedence Decision Engine]
   │  - 0. UNAVAILABLE ➔ 1. AVOID ➔ 2. WAIT ➔ 3. BUY NOW ➔ 4. Default WAIT
   │
   ▼
[Progressive Polling UI & Stepper]
```

### Deterministic Deal Score Formula

The Deal Score is computed as a pure function bounded from 0 to 100 with zero default values. Missing components are excluded and remaining weights are renormalized:

$$\text{Score} = \frac{\sum_{i} W_i \cdot C_i}{\sum_{i} W_i} \quad \text{where } C_i \text{ is present}$$

| Component | Base Weight | Description & Rationale |
|---|---|---|
| **$P$ (Price vs History)** | **0.20** | Price position vs offer's own-store 30-day daily-average: $50 + 200 \times \frac{\text{avg} - \text{price}}{\text{avg}}$ (clamped 0–100). Primary signal for immediate savings. |
| **$H$ (Historical Position)** | **0.20** | Position in observed 90-day range. Requires $\ge 7$ observed days, else `null`. Protects against artificially inflated baselines. |
| **$X$ (Cross-Store Position)** | **0.15** | Cross-store position among `SAME`-class in-stock offers. 100 if cheapest; else $100 - 400 \times \frac{\text{price} - \text{best}}{\text{best}}$. `null` if no competitors. |
| **$D$ (Discount Credibility)** | **0.15** | Advertised discount credibility. Starts at 100; subtracts 15 per notice-level and 35 per warning-level MRP anomaly. Capped at 60 if unverified. |
| **$A$ (Availability)** | **0.10** | Stock status score (100 for in-stock, 10 for out-of-stock). An out-of-stock item cannot be a great deal. |
| **$M$ (Match Confidence)** | **0.08** | Normalization & variant match certainty. Wrong product matches invalidate the deal. |
| **$T$ (Freshness Weight)** | **0.07** | Recency of observation (penalizes stale prices). |
| **$S$ (Seller Quality)** | **0.05** | Real seller-level rating ($rating \times 20$). Kept `null` if unavailable (no neutral default). |

#### Score Caps & Invariants
- If both **$P$** and **$H$** are `null`, Score is capped at **65**.
- If Data Coverage ($\sum W_i$) is $< 0.60$, Score is capped at **80**.
- Insufficient history cannot yield an EXCELLENT or GOOD verdict without cross-store verification.

---

### Decision Engine Rules (Precedence Order)

1. **UNAVAILABLE**: Source price unreadable or failed sanity checks ($P \le 0$, $P > 10,000,000$, $MRP > 10 \times P$).
2. **AVOID** (Hard evidence triggers; never triggered by "expensive" alone):
   - **A1**: Better verified alternative exists: a `SAME`-class in-stock competitor costs $\le 85\%$ of this listing and saves $\ge \text{₹}500$.
   - **A2**: Buying near peak: $\ge 14$ observed days, price $\ge 97\%$ of 90-day high, and price $\ge 105\%$ of 30-day average.
   - **A3**: Repeated unusual pricing: $\ge 2$ warning-level MRP findings.
   - **A4**: Low rating at volume: product rating $\le 2.8$ with review count $\ge 100$.
3. **WAIT**:
   - **W1**: Out of stock or availability not confirmed.
   - **W2**: Price is slightly above historical average ($103\% - 108\%$ of 30-day average with $\ge 7$ observed days).
   - **W3**: Falling price trend ($\ge 7$ observed days, daily slope $\le -0.4\%$/day) and price $> 105\%$ of 90-day low.
   - **W4**: Exactly one warning-level MRP finding.
   - **W5**: Insufficient evidence ($< 3$ observed days and $< 2$ competitors).
   - **W6**: Deal score between 50 and 69.9.
4. **BUY NOW**:
   - **B1 (History-backed)**: Score $\ge 75$, no warning-level findings, evidence $\ge$ moderate, and price $\le 97\%$ of 30-day average or $\le 103\%$ of 90-day low.
   - **B2 (Cross-store backed)**: Cheapest among $\ge 2$ competitors, score $\ge 70$, no notice/warning findings (confidence capped at 60).
5. **Default**: WAIT with low confidence.

---

### Execution Budgets & Timeouts

| Configuration Parameter | Default Value | Description |
|---|---|---|
| `SCRAPE_TIMEOUT_SECONDS` | `10.0` | Base network timeout per HTTP scrape request. |
| `ADAPTER_SEARCH_TIMEOUT_SECONDS` | `12.0` | Per-store search timeout in orchestrator and investigations. |
| `INVESTIGATION_PDP_TIMEOUT_SECONDS` | `12.0` | Source PDP page fetch & extraction budget. |
| `INVESTIGATION_STORE_TIMEOUT_SECONDS` | `12.0` | Parallel competitor store search timeout budget. |
| `INVESTIGATION_OVERALL_DEADLINE_SECONDS` | `25.0` | Hard deadline for entire investigation job before finalizing partial results. |
| `INVESTIGATION_CACHE_TTL_MINUTES` | `30` | In-flight and completed result cache TTL (stale-while-revalidate up to 6 hours). |
| `INVESTIGATION_RATE_LIMIT_PER_MINUTE` | `10` | Per-client IP rate limit token bucket for investigation endpoints. |

---

### Deal Investigation API Endpoints

#### 1. Initiate Investigation
```http
POST /api/v1/investigate
Content-Type: application/json

{
  "url": "https://www.amazon.in/dp/B0CHX1W1XY"
}
```
**Responses:**
- `202 Accepted`: Job started or in-flight deduplicated. Returns `{ "investigation_id": "...", "status": "running", "canonical_url": "...", "store_id": "amazon_in" }`.
- `200 OK`: Fresh completed cache hit. Returns `{ "investigation_id": "...", "status": "completed", "served_from_cache": true, "result": { ... } }`.
- `400 Bad Request`: Invalid URL, unsupported store, or recognized but unsupported store (`store_not_supported_yet`).
- `429 Too Many Requests`: Client IP rate limit exceeded.
- `503 Service Unavailable`: Feature disabled via `INVESTIGATION_ENABLED=false`.

#### 2. Poll Investigation Status & Result
```http
GET /api/v1/investigate/{investigation_id}
```
Returns progressive stage updates (`detected`, `product_page`, `other_stores`, `history`, `analysis`), store ladder, day-aggregated history windows, Deal Score breakdown, and verdict.

#### 3. Enhanced Price History
```http
GET /api/v1/products/{variant_key}/history?store_id=amazon_in&window=30
```
Includes calendar-day aggregated points, daily summaries, 7/30/90/180-day window metrics, and backwards-compatible legacy keys.

---

### Running Automated Test Suites

```bash
# Backend test suite (all 377 unit & integration tests)
cd backend
.venv\Scripts\python.exe -m pytest tests/ -m "not live" -v

# Frontend pure render & security tests (Node.js built-in runner)
node --test frontend_tests/test_investigate.mjs
```





---

### Decision-First Product Comparison Engine

DealFinder features an enterprise-grade, Decision-First Multi-Product Comparison Engine that evaluates 2 to 4 products side-by-side strictly from local indexed database records (SLA: p95 < 300ms; zero live scraping on comparison requests).

#### Core Intelligence Principles
1. **Zero Hallucination Policy:** Specifications, reviews, ratings, seller metrics, and policies are never fabricated. Missing fields serialize as `null` with a machine-readable reason code (`"not_collected"`, `"insufficient_history"`, `"conflicting_sources"`) and render neutrally as `"Not available"`.
2. **Dynamic Weight Renormalization:** Missing domains do not penalize a product with score 0. Active weights across present domains (`price_value`, `spec`, `review`, `seller`, `availability_freshness`) are dynamically renormalized to sum to 1.0. Data coverage is tracked transparently.
3. **Decisive Verdict Guardrails:**
   - Minimum Data Coverage: $\ge 0.50$ required for all compared products; otherwise yields `insufficient_data`.
   - Margin Threshold: A winner must lead by $\ge 5.0$ composite points; otherwise yields `too_close_to_call`.
   - Out-of-Stock Disqualification: Out-of-stock items can never be declared the overall winner.
   - Order Invariance: Comparing $[A, B]$ produces identical scores, margins, and verdict as $[B, A]$.
4. **Honest Date Windows:** 30d, 90d, and 180d historical statistics are provided ONLY when the real longitudinal span supports them. If only 12 days exist, DealFinder labels "12 days of data" and marks 90d/180d windows unavailable.
5. **Bayesian Review Adjustments:**
   $$RV = \frac{v}{v+m} \cdot R + \frac{m}{v+m} \cdot C$$
   Prior count $m = 50$, category mean fallback $C = 4.0$. Ensures 4.5★ from 12,000 verified buyers reliably outranks 4.9★ from 7 unverified reviews.
6. **Marginal Value ROI:**
   Calculates extra cost, extra score, and points per ₹1,000 INR premium, classifying upgrades into deterministic bands: `clearly_worth_it`, `marginal`, `not_worth_it`, and `cannot_assess`.

#### Comparison Endpoints

##### 1. Head-to-Head Comparison
```http
GET /api/v1/compare?keys=var_iphone16_128,var_galaxy_s24_256&persona=budget&profile=smartphones
```
**Query Parameters:**
- `keys` (required): 2 to 4 comma-separated variant keys or product IDs. Validates against duplicate keys (400), under-minimum (400), over-maximum (400), and nonexistent keys (404).
- `persona` (optional): Buyer persona weighting profile (`budget`, `performance`, `long_term`).
- `profile` (optional): Category specification weighting override (`smartphones`, `laptops`, `tvs`, `audio`, `appliances`, `kitchen`, `generic`).

##### 2. Smart Comparable Suggestions
```http
GET /api/v1/compare/suggest?key=var_iphone16_128&limit=6
```
Returns peer items in the same category within a $\pm 35\%$ price band, prioritized by in-stock availability and Deal Score.

#### Database Schema Additions
- `offers.product_rating` (`REAL`) & `offers.product_rating_count` (`INTEGER`): Separates customer product reviews from merchant seller ratings.
- `product_specs` (`product_id`, `spec_key`, `spec_value`, `unit`, `source`, `source_url`, `extracted_at`, `confidence`): Long-form specification storage with indexed `(product_id, spec_key)`.
- `offer_policy` (`variant_key`, `store_id`, `return_days`, `warranty_months`, `delivery_days`, `delivery_fee`, `source_url`, `last_checked_at`): Verified retailer terms.
