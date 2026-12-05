# DealFinder Rebuild — Implementation Plan (Phase 0)

**Status:** Awaiting user approval (**STOP gate** — no implementation has started).  
**Target Architecture:** DB-first FastAPI API + PostgreSQL + Redis + tiered workers (`worker-http`, `worker-playwright`, `worker-browser-use`, `scheduler`) + separate Telegram bot + rebuilt responsive web frontend.

---

## 1. Repository Map

### 1.1 Reusable Core Modules (Keep & Port/Wire into New Pipeline)
| Module | Role | Reusability Assessment |
|---|---|---|
| `backend/app/normalize.py` | Conservative attribute normalization (`storage`, `ram`, `gpu`, `cpu`, `screen_size`, `color`, `brand`, `is_valid_product_url`) | **Reusable.** Keep "unknown stays `None`" philosophy. |
| `backend/app/matching.py` | `specs_conflict` hard veto, `group_offers_into_variants`, `canonical_title`, `accessory_guard_check` | **Reusable.** Keep hard veto before fuzzy matching; add GTIN/ASIN/FSN-first linking and borderline review queue. |
| `backend/app/query_parser.py` | Deterministic budget (`under 60k`), brand, and spec extraction | **Reusable & Extend.** Add category detection, model tokens, accessory intent. |
| `backend/app/scoring.py`, `pricing.py`, `empirical_scorer.py` | Fake-discount detection, `compute_confidence`, `compute_deal_score_v2` | **Reusable with fixes.** Enforce same-listing history & minimum distinct days/observations. |
| `backend/app/adapters/scrapers/price_utils.py` | Currency-aware `parse_price` and `parse_discount_pct` | **Reusable.** Rejects bare-number vote noise like `"894° Boat Rockerz"`. |
| `backend/app/services/image_extractor.py` | JSON-LD / OG / Twitter image extraction & `validate_image_url` | **Reusable with fix.** Already uses `TRUSTED_IMAGE_DOMAINS`; verify `"pixel"` regex doesn't block Google Pixel URLs. |
| `backend/app/adapters/scrapers/*.py` & `backend/tests/fixtures/` | Pure `parse_*_search_html` functions + saved HTML fixtures | **Reusable.** Keep pure parser pattern; wire into Tier 2/3 workers and populate `seller_name` & canonical SKUs. |
| `backend/app/services/affiliate.py`, `bot/formatting.py` | Official affiliate URL tagging and Telegram formatting | **Reusable.** |
| `backend/app/category_matrix.json` | 14+ categories and seed discovery queries | **Reusable** by the standalone `scheduler` process. |

### 1.2 Outdated / Deprecated Components (Replace Incrementally)
| Component | Issue | Replacement |
|---|---|---|
| `backend/app/main.py` `/api/v1/search` live-scrape path + `orchestrator.py` | Runs live store scrapes inside HTTP requests; `search/swr_cache.py` & `router.py` still call live scrapers on miss | **DB-first search** (`PostgreSQL` FTS + `pg_trgm`) + Redis `discovery_task` coalescing (`202`-style poll/SSE). |
| `backend/app/db.py` (1,800+ lines, raw `sqlite3` + global `threading.RLock`) | Single-process lock contention, duplicate `CREATE TABLE` definitions, mixed history | **SQLAlchemy 2.x + Alembic** against PostgreSQL. |
| `backend/app/adapters/mock_catalog.py`, `mock_store.py` | Mock adapters living inside `app/` | Move/restrict all mock adapters to `backend/tests/` only. |
| `backend/app/adapters/scrapers/ddg_fallback.py` | Regex-parses prices from DuckDuckGo snippets for user-facing results | Remove from user-visible results; internal lead discovery at most. |
| `backend/app/services/scheduler.py` + `bot/main.py` coupling | Previously coupled to bot; duplicate `worker.py` vs `scheduler.py` | Dedicated `scheduler` process enqueueing Redis jobs; `bot` is read-only + task enqueue. |
| `frontend/index.html`, `app.js` (~7,400 lines), `style.css` (~5,300 lines) | Monolithic vanilla JS SPA with dark/neon legacy styling and stale copy | Clean, responsive, light-first web app (see D3). Keep current files until parity. |
| `mobile/` & `edge-worker/` | Previous experimental directories on branch | Left untouched unless explicitly asked to archive/remove later. |

---

## 2. Verification of Section 1.2 Findings

Every item in Section 1.2 was checked directly against the current repository (`718` tests collected via `pytest --collect-only`):

| # | Claim in Section 1.2 | Verification Status | Exact Current State in Repo |
|---|---|---|---|
| 1 | `orchestrator.py` calls `logger.warning` without defining `logger` | **Corrected (Already Fixed)** | `orchestrator.py:20` defines `logger = logging.getLogger("dealfinder.orchestrator")`. |
| 2 | `_apply_intent_filters` inner `continue` makes spec filtering a no-op | **Corrected (Refactored)** | `orchestrator.py:955-977` now delegates to `requirements.normalize_requirements` and `evaluate_product_requirements` instead of the buggy inner `continue` loop. Needs explicit regression tests in Phase 3. |
| 3 | Circuit breaker only fed by `desidime_feed`, real adapters never report | **Corrected (Partially Fixed)** | `orchestrator.py:188,220,241,259`, `job_manager.py`, `category_scanner.py`, and `investigation.py` now call `is_adapter_available` and `record_adapter_result`. **However**, it is still SQLite-backed and split across `circuit_breaker.py`, `circuit_breaker_manager.py`, and `retailer_guard.py`. Unify in Redis (`domain_state`) in Phase 4. |
| 4 | `scheduler._gather_candidate_deals` adds `len(adapters)` unconditionally | **Corrected (Already Fixed)** | `scheduler.py:360` now uses `cat_metrics.get("successful", 0)` and per-item tracking. |
| 5 | Scheduler only runs inside Telegram bot; `build_application()` raises without token | **Corrected (Partially Fixed)** | `backend/app/worker.py` and `main.py::_startup` (`ENABLE_WEB_SCHEDULER`) were added, **but** `bot/main.py:53` still raises `RuntimeError` without `TELEGRAM_BOT_TOKEN` and `worker.py` still runs APScheduler inline instead of a Redis queue. |
| 6 | `price_history` written per search, `get_history(variant_key)` ignores `store_id`, stats need only 5 points | **Confirmed** | `db.py:1803-1818` `get_history(variant_key)` has `WHERE variant_key = ?` with **no `store_id` filter**, mixing all stores. `pricing.py:69-73` gates on `7` days / `5` points, and searches still trigger observations. |
| 7 | `DuckDuckGoFallbackAdapter` extracts regex prices from snippets and flows to users | **Confirmed** | `orchestrator.py:112-123` calls `DuckDuckGoFallbackAdapter` when `total_matches == 0` and returns its results to users; `ddg_fallback.py:107` uses `parse_price(body)`. |
| 8 | `DealFeedAdapter` parses price via `parse_price` falling back to bare numbers like `"894°"` | **Partially Confirmed** | `price_utils.py:37` now requires the *entire* stripped string to be numeric for bare numbers (fixing `"894° Boat Rockerz"`), **but** `deal_feed.py:44,113,118` still extracts prices from feed text/HTML and treats DesiDime as a direct price source instead of a lead-only source. |
| 9 | `base_scraper.py` states "no evasion" but uses `curl_cffi` Chrome TLS impersonation & browser profiles | **Confirmed** | `base_scraper.py:61,68,243` imports `curl_cffi.requests.AsyncSession`, defines `BROWSER_PROFILES` (Chrome 126), and uses `curl_cffi` first. Needs Decision **D2**. |
| 10 | Frontend chart reads `p.date` instead of `observed_at`; `/products/{key}/offers` shape mismatch | **Corrected (Chart Fixed) / Confirmed (Offers)** | `frontend/app.js:7309,7335` now reads `p.observed_at`. `main.py:985-1010` flattens `ScoredOffer` for recent searches with a backward-compat nested copy, while DB fallback still differs in fields — unify in Phase 2/3. |
| 11 | `/api/v1/admin/*` unauthenticated; `/admin/store-health` fires live scrapes on GET; CORS is `*` | **Partially Fixed / Confirmed** | `main.py:1428-1503` now uses `Depends(require_admin_key)` (though dev mode allows open access if `ADMIN_API_KEY` is empty), and `allow_origins=settings.cors_origins_list` replaces `*`. **Confirmed:** `GET /api/v1/admin/store-health` (`main.py:1445-1458`) still fires live `await a.search("iphone")` scrapes on a GET request! |
| 12 | `RawOffer.seller_name` and bank offers never populated | **Confirmed** | `models.py` defines `seller_name`, but `backend/app/adapters/scrapers/*.py` has **0** assignments to `seller_name`, and no `bank_offers` table/model exists. |
| 13 | Amazon fixture contains an accessory (`iPhone 16 Silicone Case`) with no filter | **Confirmed in fixture / Partially fixed in orchestrator** | `backend/tests/fixtures/amazon_search.html:22` has `"iPhone 16 Silicone Case (Not a Phone)"`. `orchestrator.py:887` filters phone cases for `smartphones`, but category/accessory filtering is not enforced uniformly in DB queries. |
| 14 | `REJECT_KEYWORDS` includes `"pixel"`, `TRUSTED_IMAGE_DOMAINS` unused | **Corrected (Already Fixed)** | `image_extractor.py:56-77,107` uses `"tracking_pixel"` + `_TRACKING_PIXEL_RE` (not bare `"pixel"`), and actively checks `TRUSTED_IMAGE_DOMAINS`. |
| 15 | README and config disagree; `pytest.ini` missing `live` marker | **Partially Fixed / Confirmed** | `README.md:169,249` and `config.py:82` both say `60` minutes now, **but** `bot/main.py` still logs stale daily scan text, `README.md` test counts are stale, and `pytest --collect-only` emits `PytestUnknownMarkWarning: Unknown pytest.mark.live` because `pytest.ini` does not register `live`. |

---

## 3. Adapter Evaluation Matrix (Live Polite Probe Results)

Each store was probed once politely (`httpx`, honest `User-Agent: DealFinderBot/1.0`, no cookies/evasion) alongside existing fixtures:

| Store | `robots.txt` & ToS Notes | Live Probe (`httpx`) | JSON-LD? | JS Rendering Required? | Official API / Affiliate Feed | Recommended Tier & Strategy |
|---|---|---|---|---|---|---|
| **Amazon.in** | `robots=200`. Disallows `/dp/product-availability/`, `/dp/rate-this-item/`, filtered `/s?k=*&rh=n*p_*`. | `503` (`len=1,283`) on plain `httpx` search page. | No (on 503) | Yes for dynamic PDP/offer drawers. | **Amazon Creators API / PA-API 5.0** (free with approved Associates account; provides price, MRP, image, availability). | **Tier 1 (PA-API / Creators API)** primary. **Tier 3 (Playwright)** only for permitted PDP checks; **Tier 4 (Browser Use)** only for collapsed bank/EMI offer modals if needed. |
| **Flipkart** | `robots=200`. Disallows empty for Googlebot; check standard `/search` ToS. | `200` (`len=147,633`). | Yes (`jsonld=True`). | Partial (SSR HTML has cards; PDP bank offers/variants may use JS). | **Flipkart Affiliate API** (free, approval-gated; provides catalog/price/stock/URL). | **Tier 1 (Flipkart Affiliate API)** primary + **Tier 2 (`httpx` + JSON-LD/link-heuristic)**. **Tier 3 (Playwright)** for JS PDP offers. |
| **Croma** | `robots=200`. Disallows `/list/`, `*?sort=*`, login/ATP endpoints. | `200` (`len=423,214`). | Yes (`jsonld=True`). | No for search HTML; yes for some PDP pin/offer widgets. | Affiliate networks (Cuelinks / Admitad / vCommission feeds). | **Tier 2 (`httpx` + JSON-LD/CSS)** primary. **Tier 3 (Playwright)** for PDP bank offer tabs. |
| **Tata CLiQ** | `robots=200`. **Explicitly `Disallow: /search/`** for `User-agent: *`. | `200` (`len=14,164`), SPA shell. | Yes (`jsonld=True` in shell/PDPs). | Yes (React SPA). | Affiliate feeds (Cuelinks / Admitad). | **Respect `robots.txt`:** do NOT crawl `/search/`. Use **Tier 1 affiliate feeds** + **Tier 2/3** only on allowed `/p-` PDP URLs. |
| **Reliance Digital** | `robots=403` on plain `httpx`. | `403` (`len=385`) WAF/edge block. | Unknown (blocked). | Likely SPA/WAF-gated. | Affiliate feeds (Cuelinks / Admitad). | **Tier 1 affiliate feeds** primary. **Tier 3 (Playwright)** only if permitted without WAF block; otherwise auto-pause on 403. |
| **Snapdeal** | `robots=200`. Disallows `/purchaseComplete*`, `/partners/`, `*?aff_id=`. | `200` (`len=236,003`). | Yes (`jsonld=True`). | No. | Affiliate feeds (vCommission / Admitad). | **Tier 2 (`httpx` + JSON-LD/CSS)** primary. No Playwright/Browser Use needed. |
| **DesiDime** | `robots=200`. Disallows `/goto/`, vote/reply endpoints. | `403` (`len=5,503`) on `/deals.rss` with bot UA. | No. | No (RSS/HTML). | Public community deal feed. | **Lead source only.** Never store DesiDime-parsed prices; resolve product title/merchant URL to merchant Tier 1/2/3. |

---

## 4. Decisions Requiring Your Approval (D1–D5)

### D1 — LLM for Browser Use (Cost)
`browser-use` requires an LLM to drive browser actions. Typical product/offer extraction takes **4–8 agent steps** (~1,500–3,000 input tokens + ~300 output tokens per step ≈ 10k–20k tokens per task):
- **Option A — Local Ollama** (e.g., `qwen2.5:14b` or `llama3.1:8b`): **₹0/month**, private, no API key — **but** slower (10–30s/step on CPU/mid-GPU) and lower JSON/tool-calling reliability.
- **Option B — Hosted API (e.g., Gemini 2.5 Flash or GPT-4o-mini)**: **~\$0.002–\$0.005 per task** (~₹150–₹400/month for 1,000 irregular-offer tasks). Fast and reliable.
- **Option C — Browser Use Cloud**: Managed browser + LLM, paid per step/minute (higher cost, unnecessary when we already run Playwright in Docker).
- **Recommendation:** **Option A (Ollama) as default zero-cost provider** behind a `BrowserAgentRunner` interface, with **Option B (Gemini Flash / OpenAI)** supported via env config if you approve a small monthly API budget later. **Please confirm Option A vs Option B.**

### D2 — Scraper Transport Honesty
- **Current state:** `base_scraper.py` uses `curl_cffi` Chrome TLS impersonation and `BROWSER_PROFILES`.
- **Recommendation:** Replace `curl_cffi` impersonation and rotating spoofed headers with **plain `httpx`** and an honest, identifiable `User-Agent` (e.g. `DealFinderBot/1.0 (+<contact_url>)`), configured via `SCRAPER_USER_AGENT`.
- **Trade-off:** Sites with strict WAFs (Amazon.in, Reliance Digital) will return `503`/`403` more often on Tier 2 HTTP, which reinforces prioritizing **Tier 1 official/affiliate APIs** and **Tier 3 Playwright** (for permitted JS-rendered pages) with automatic domain pause on blocks. **Please confirm removing `curl_cffi` impersonation.**

### D3 — Frontend Stack
- **Recommendation:** **Vite + React + TypeScript + Tailwind CSS + TanStack Query + Recharts (or lightweight SVG/uPlot)**, built into `frontend/dist/` and served by FastAPI `StaticFiles` (or Vite dev server locally).
- **Justification vs Vanilla JS:** Current `frontend/app.js` is ~7,400 lines of global-state DOM manipulation, prone to routing/chart/state bugs. React + TanStack Query gives URL-driven filter/sort state, automatic polling for `discovery_task`, clean component testing (Vitest + Testing Library), and strict TypeScript contracts with FastAPI. Adds a free Node 20 build step. **Please confirm.**

### D4 — Queue Library
- **Comparison:**
  - **Celery:** Heavy, sync-first, awkward with native `asyncio` Playwright / Browser Use.
  - **RQ:** Sync-only by default, weak async support.
  - **Dramatiq:** Good, but async support is secondary (`asyncio` middleware).
  - **`arq` (v0.26.x):** Pure `asyncio` Redis queue built on `redis.asyncio`, lightweight, supports deferred/scheduled jobs, retries with backoff, job deduplication via `_job_id`, and clean graceful shutdown — ideal for `httpx`, async `playwright`, and async `browser-use`.
- **Recommendation:** **`arq`** + custom atomic Redis Lua scripts for per-domain concurrency, jittered interval rate limiting, daily budgets, and domain pause state. **Please confirm `arq`.**

### D5 — Hosting Assumptions
- **Recommendation:** **100% local `docker-compose`** (`postgres:16-alpine`, `redis:7-alpine`, `api`, `worker-http`, `worker-playwright`, `worker-browser-use`, `scheduler`, `bot`) — **₹0/month**. No managed cloud hosting assumed unless you request it later. **Please confirm.**

---

## 5. Phase-by-Phase Plan, Risks & Rollback

| Phase | Scope | Effort | Key Risks & Mitigations | Rollback |
|---|---|---|---|---|
| **1. Infra Foundation** | `docker-compose.yml` (PG 16, Redis 7, API, workers), SQLAlchemy 2.x + Alembic, consolidated `.env.example`, SQLite→PG migration script | 1–2 days | SQLite DB lock or dirty mock rows → run migration offline against snapshot; filter mock URLs. | Keep SQLite `db.py` untouched behind feature flag until Phase 3 parity. |
| **2. Data Model** | Alembic tables (`stores`, `products`, `store_listings`, `price_observations`, `raw_extractions`, `bank_offers`, `discovery_tasks`, `scrape_runs`, `domain_state`) | 1 day | Schema churn → keep `raw_extractions` retention & clean FK indexes. | `alembic downgrade -1`. |
| **3. DB-First Search** | Remove live scrapes from `/api/v1/search`; PG `tsvector` + `pg_trgm` retrieval; Redis `SET NX` task coalescing; `GET /api/v1/discovery/{task_id}`; negative cache; 40-query relevance test set | 2 days | Empty DB on first boot → run `scheduler` seed + SQLite migrated listings. | Toggle `USE_LEGACY_LIVE_SEARCH=true` temporarily until Phase 4 passes. |
| **4. Workers & Rate-Limit Prevention** | `arq` workers + Redis Lua per-domain limiter (1–2 concurrent, 3–5s + jitter, daily budget), `Retry-After` + backoff, escalating domain pause (15m→1h→6h→24h), `/metrics` Prometheus, auth-protected admin page | 2–3 days | Worker starvation or stuck locks → TTLs on all Redis locks, dead-letter queue, graceful SIGTERM. | Drain queues; pause domains via admin API. |
| **5. Tiered Sources** | Tier 1 interfaces (Amazon PA-API, Flipkart Affiliate, Cuelinks/Admitad); Tier 2 `httpx`+JSON-LD; Tier 3 Playwright worker; Tier 4 `BrowserAgentRunner` (`browser-use` pinned, schema + DOM-evidence validation); lead-only DesiDime; remove DDG pricing | 2–3 days | `browser-use` Python version / LLM reliability → isolate in `worker-browser-use`, strict timeouts & DOM price verification. | Disable Tier 4 flag; fall back to Tier 1/2/3. |
| **6. Validation Pipeline** | URL/domain checks, `MRP >= price`, outlier price-jump re-verification flag, accessory veto, provenance tracking | 1 day | False positives on price jumps → configurable threshold & re-verify queue. | Adjust validation thresholds in config. |
| **7. Price History & Discounts** | Per-listing append-only observations; ≥7 distinct days + ≥N observations for verified discount / fake-discount flags; `compute_deal_score_v2` | 1 day | Fewer deals show "Verified Discount" initially → honest `"not enough history yet"` copy. | Config-driven minimum day/point thresholds. |
| **8. Bank & Card Offers** | `bank_offers` model, deterministic effective-price calculator, auto-expiry on `valid_to` | 1 day | Ambiguous offer terms → display raw terms text without computing effective price. | Hide computed effective price when non-deterministic. |
| **9. Frontend Rebuild** | Clean, calm, accessible React+TS website (light default + dark toggle, no neon/glows, URL state, polling/SSE discovery, fixed `observed_at` chart, bank offers, protected admin dashboard) | 2–3 days | Parity gaps vs old SPA → keep old `frontend/index.html` until all routes pass smoke tests. | Serve legacy `frontend/` directory. |
| **10. Telegram Bot** | Standalone `bot` process reading PG + enqueueing discovery tasks; alerts from new tables + bank offers | 1 day | Bot blocking on slow discovery → reply with partial PG results + async follow-up. | Disable `bot` compose profile. |
| **11. Testing & Hardening** | Migrate & fix tests, fake store server (429+`Retry-After`, 403, CAPTCHA, timeout), 100-concurrent-search load test, `pytest.ini` `live` marker | 1–2 days | Flaky timing tests → inject fake clocks & local `aiohttp`/`uvicorn` test server. | N/A (verification gate). |
| **12. Documentation** | `README.md`, `docs/OPERATIONS.md`, `docs/SOURCES.md`, `docs/ARCHITECTURE.md` | 0.5 day | Drift → verify all commands & env vars directly. | N/A. |

---

## 6. SQLite → PostgreSQL Data Migration Plan

Source database: `backend/app/dealfinder.db`.  
One-off idempotent CLI script (`backend/app/cli/migrate_sqlite_to_pg.py`) using batched `INSERT ... ON CONFLICT DO NOTHING`:

1. **Migrate:**
   - `categories` → `categories`
   - `products` (excluding rows whose URLs match mock patterns: `.example`, `localhost`, `127.0.0.1`, `mock_`) → `products` + `stores`
   - `offers` / `deals` (excluding mock URLs) → `store_listings`
   - `price_history` / `price_observations` (excluding mock rows, **preserving exact original `observed_at` timestamps**, mapped to `(store_id, listing_id)`) → `price_observations`
   - `subscribers`, `telegram_users`, `price_alerts`, `watchlist` → corresponding PG tables
2. **Do NOT Migrate:**
   - `search_cache`, `seen_deals` mock rows, `scheduler_locks`, `retailer_circuit_states` (reset cleanly in PG/Redis).
3. **Never synthesize history:** Any migrated listing with fewer than the configured minimum distinct days will honestly display `"not enough history yet"`.

---

## Approval Needed Before Phase 1

Please review `docs/IMPLEMENTATION_PLAN.md` and confirm:
1. **D1:** Local **Ollama** (free) vs hosted LLM API (paid) for `worker-browser-use`?
2. **D2:** Confirm replacing `curl_cffi` TLS impersonation / spoofed browser profiles with plain `httpx` + honest `User-Agent`?
3. **D3:** Confirm **Vite + React + TypeScript + Tailwind + TanStack Query** for the frontend rebuild?
4. **D4:** Confirm **`arq`** + Redis Lua rate limiters for the worker queue?
5. **D5:** Confirm local **`docker-compose`** (PostgreSQL + Redis, ₹0/month)?

**STOPPED at Phase 0 gate — waiting for your approval to begin Phase 1.**
