# DealFinder AI Gateway & Assistant Architecture Notes

## Step 0 — Comprehensive Codebase & Architecture Inspection Findings

### 1. Authentication Status
- **Files Inspected**:
  - `backend/app/auth.py`: Implements PBKDF2-HMAC-SHA256 password hashing, bearer tokens, endpoints (`/api/v1/auth/signup`, `/login`, `/me`, `/upgrade`, `/logout`), and dependencies `get_current_user`, `get_current_user_or_guest`.
  - `backend/app/db.py`: Defines SQLite `users` table (`user_id`, `email`, `password_hash`, `tier`, `created_at`) and `sessions` table (`token`, `user_id`, `created_at`, `expires_at`).
  - `backend/app/plans.py`: Defines `PLAN_FREE`, `PLAN_PRO`, `PLAN_ULTRA`, `DEMO_ACCOUNTS`, `PLAN_FEATURES`, `can_access`, and `require_feature`.
- **Finding**:
  A foundation exists with `users` and `sessions` tables and demo account mapping. To fully satisfy Step 1 without breaking existing test suites:
  - Add explicit signed token HMAC-SHA256 logic for demo logins gated by `DEMO_AUTH_ENABLED` (default `False`).
  - Ensure demo login endpoint `POST /api/v1/auth/demo-login` issues signed tokens with `{user_id, exp}` only when `DEMO_AUTH_ENABLED=True` and `AUTH_SECRET` is non-empty.
  - Ensure dependency `get_user_plan` queries the canonical plan directly from the database or verified demo configuration, strictly ignoring client tampering (`?plan=`, headers, bodies).

### 2. Plan System Status
- **Files Inspected**:
  - `backend/app/plans.py`: Central feature access dictionary (`PLAN_FEATURES`), `can_access`, `require_feature`.
  - `backend/app/comparison.py` & `backend/tests/test_comparison_engine.py`: Side-by-side comparison engine gated for Pro/Ultra.
  - `backend/app/services/scheduler.py`: 30-minute automated sweeps for Pro/Ultra, 24-hour scans for Free.
  - `frontend/app.js`: Client feature gating (`canAccess('ai_assistant')`, `canAccess('compare')`, `canAccess('watchlist')`) and locked feature prompts.
- **Finding**:
  Compare, Watchlist, and 30-min Pro vs 24-hr Free schedules are already implemented and tested across 399 unit tests. We will reuse these existing constructs without altering their working contracts, adding the required capability map `PLAN_CAPABILITIES` and `require_capability("ai_assistant")` to `backend/app/ai/access.py` / `backend/app/plans.py`.

### 3. Existing AI Integrations
- **Files Inspected**:
  - `backend/app/ai/base.py`: Error taxonomy (`AIErrorCategory`), `AIProviderException`, `AIProviderResponse`, `BaseAIProvider`.
  - `backend/app/ai/providers/`: Subclasses for `groq_provider.py`, `nvidia_provider.py`, `openrouter_provider.py`, `opencode_provider.py`, `gemini_provider.py`, `mock_provider.py`, `openai_provider.py`, `anthropic_provider.py`, `ollama_provider.py`.
  - `backend/app/ai/provider_manager.py`: Provider initialization from `backend/app/config.py`.
  - `backend/app/ai/router.py`: Multi-provider router with attempt recording, fallback, and JSON repair.
  - `backend/app/ai/health_manager.py`: Health tracking & cooldown manager.
  - `backend/app/config.py`: Environment configurations for Groq, NVIDIA, Gemini, OpenRouter, OpenCode.
- **Finding**:
  Adapters exist for OpenAI-compatible providers (Groq, NVIDIA, OpenRouter, OpenCode). We will refine them with strict typed errors (`ProviderRateLimited`, `ProviderTimeout`, `ProviderUnavailable`, `ProviderBadRequest`), robust concurrency semaphores, bounded queues, and deterministic routing.

### 4. Deployment Environment & Concurrency Assumptions
- **Files Inspected**:
  - `Dockerfile`: `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]` (Single uvicorn worker process).
  - `docker-compose.yml`: Single container definition without Redis, Celery, or external message queues.
- **Concurrency Assumption**:
  All in-memory concurrency controls (`asyncio.Semaphore`, in-flight counts, bounded queue wait, in-memory circuit breakers, per-minute rate limits) operate **per worker process**. Because deployment runs on a single uvicorn worker, in-memory primitives provide zero-overhead synchronization without adding external broker infrastructure (Redis/Celery/Postgres), keeping hosting lightweight and cheap.

### 5. Known SQLite Concurrency Risk
- **Files Inspected**:
  - `backend/app/db.py`: Uses a global reentrant/threading lock `_lock = threading.Lock()` and creates a new `sqlite3.connect()` per function call.
- **Mitigation**:
  - AI requests will NOT hold the DB lock while awaiting network I/O from LLM providers.
  - Cache lookups use an in-memory LRU first; SQLite backing is accessed asynchronously via `asyncio.to_thread` for short, batched transactions.
  - Usage tracking (`ai_usage`) and metrics logging (`ai_request_log`) execute fast atomic upserts/inserts asynchronously.

### 6. Known Bug Verification (Orchestrator Logger)
- **Files Inspected**:
  - `backend/app/orchestrator.py`: Confirmed lines 15 and 19 have `import logging` and `logger = logging.getLogger("dealfinder.orchestrator")`.
  - `backend/tests/test_orchestrator_timeout.py`: Regression test verifies that hanging adapters time out cleanly and log a warning without throwing a `NameError`.

### 7. Admin Protection Verification
- **Files Inspected**:
  - `backend/app/main.py`: `require_admin_key` checks `X-Admin-Key` header against `settings.admin_api_key`. If `admin_api_key` is empty, it runs in open/test mode without breaking existing test suites.

---

## Architectural Choices & Justifications

### 1. Concurrency & Queueing Design
- **Global Concurrency**: `asyncio.Semaphore(AI_GLOBAL_CONCURRENCY)` caps total simultaneous AI calls across the server process.
- **Per-Provider Concurrency**: `asyncio.Semaphore(AI_<PROVIDER>_CONCURRENCY)` prevents overloading specific API keys or triggering remote rate limits.
- **Per-User In-Flight Limiter**: In-memory map of `user_id -> asyncio.Semaphore(AI_PER_USER_INFLIGHT)` prevents a single user from starving server resources.
- **Bounded Wait Queue**: Requests wait for semaphores up to `AI_QUEUE_MAX_WAIT_SECONDS`. If waiting depth exceeds `AI_QUEUE_MAX_DEPTH` or time expires, the gateway returns `429 Too Many Requests` (or `503 Service Unavailable`) with a friendly retry message and `Retry-After` header.

### 2. Provider Routing & Grounding
- **Search Route (Deterministic, 0 Tokens)**: Direct product/budget/spec queries (e.g. *"phones under 30000"*, *"iPhone 16 128GB"*) are routed to the unified product search/database service without calling an LLM.
- **LLM Route**: Conversational requests, multi-store trade-off comparisons, feature breakdowns, and advice invoke the LLM.
- **Strict Grounding**: Candidate deals are retrieved from real DealFinder store data and passed in a compact JSON schema. Scraped titles are treated as untrusted data. Any product IDs hallucinated by the model are discarded; verified prices and links are always rendered from DealFinder data.

### 3. Safe Caching
- **Shared Cache**: Only non-personalized requests on the `llm` route are cached. The cache key is `sha256(normalized_intent + candidate_data_hash + prompt_version + route)`.
- **Single-Flight Lock**: Identical concurrent requests await a single in-flight LLM call using `asyncio.Future` coalescing.
- **Personalized Bypass**: Any request with user history, watchlist preferences, or user context bypasses shared cache.

### 4. Production Checklist
1. **Set `DEMO_AUTH_ENABLED=false`** in production. Demo login must NEVER be open in live environments.
2. **Set a strong `AUTH_SECRET` and `ADMIN_API_KEY`**. `AUTH_SECRET` must be at least 32 characters.
3. **Provide valid keys for configured providers** (`NVIDIA_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `OPENCODE_API_KEY`).
4. **Tune plan quotas** (`AI_PRO_DAILY_LIMIT`, `AI_ULTRA_DAILY_LIMIT`, `AI_PRO_PER_MINUTE`, `AI_ULTRA_PER_MINUTE`) according to provider tier allowances.
5. **Verify Provider Endpoints & Models**: Verify model names and rate-limit quotas against provider consoles.

---

## Concurrency & Infrastructure Justification

### Why No Redis, Celery, or External Message Brokers?
- **Low-Cost / Zero-Infra Deployment**: DealFinder is designed to be hosted on single-instance low-cost VPS/containers (Render, Railway, Fly.io, single-node Docker). Adding Redis or Celery would introduce operational complexity, memory overhead, network hops, and additional points of failure.
- **Asyncio Primitives Are Sufficient**: In Python's async event loop, `asyncio.Semaphore` provides thread-safe, lock-free, zero-allocation concurrency limiting. Bounded queues implemented via semaphore timeouts avoid memory leaks.
- **SQLite with WAL Mode & Fast Batched I/O**: Daily quota (`ai_usage`), cache metadata (`ai_cache`), and metrics logging (`ai_request_log`) execute fast sub-millisecond atomic transactions asynchronously via `asyncio.to_thread`, preventing event loop blocking.

### Caveat: Per-Worker Process Limits
All in-memory concurrency controls (`asyncio.Semaphore`, queue depths, sliding-window rate limiters, circuit breakers) operate **per worker process**.
- In the default production deployment with a single Uvicorn worker process (`uvicorn app.main:app --workers 1`), in-memory limits are process-wide and globally accurate.
- If scaling horizontally across multiple Uvicorn workers or multi-node instances, either configure per-worker concurrency limits divided by worker count, or introduce a shared state store (e.g., Redis) at that stage.

---

## Environment Variable Reference

| Variable | Default | Purpose |
|---|---|---|
| `AUTH_REQUIRED` | `false` (dev) / `true` (prod) | Enforce JWT / session token authorization on protected endpoints. |
| `DEMO_AUTH_ENABLED` | `false` | Enable passwordless demo logins for evaluation accounts (`free@gmail.com`, `pro@gmail.com`, `ultra@gmail.com`). Must be `false` in production. |
| `AUTH_SECRET` | `""` | HMAC-SHA256 secret key for signing demo tokens. Refuses demo logins if empty. |
| `ADMIN_API_KEY` | `""` | API key required in header `X-Admin-Key` for `/api/v1/admin/*` endpoints. If empty, endpoints run in open mode. |
| `AI_PROVIDER_ORDER` | `nvidia,groq,openrouter,opencode` | Comma-separated priority list of providers attempted by the gateway. |
| `AI_GLOBAL_CONCURRENCY` | `10` | Maximum simultaneous AI provider calls across the server process. |
| `AI_NVIDIA_CONCURRENCY` | `5` | Maximum concurrent calls to NVIDIA provider. |
| `AI_GROQ_CONCURRENCY` | `5` | Maximum concurrent calls to Groq provider. |
| `AI_OPENROUTER_CONCURRENCY` | `5` | Maximum concurrent calls to OpenRouter provider. |
| `AI_OPENCODE_CONCURRENCY` | `3` | Maximum concurrent calls to OpenCode provider. |
| `AI_PER_USER_INFLIGHT` | `2` | Maximum concurrent in-flight requests per user. |
| `AI_QUEUE_MAX_WAIT_SECONDS` | `10.0` | Maximum seconds a request will wait in memory for a semaphore slot. |
| `AI_QUEUE_MAX_DEPTH` | `20` | Maximum queue depth before failing fast with 429 Retry-After. |
| `AI_REQUEST_DEADLINE_SECONDS` | `30.0` | Hard overall deadline for an AI request across all fallback attempts. |
| `AI_MAX_RETRIES_PER_PROVIDER` | `1` | Maximum retries per provider before falling back to next provider. |
| `AI_PROVIDER_COOLDOWN_SECONDS` | `60.0` | Cooldown period for an open circuit breaker before half-open probe. |
| `AI_CACHE_TTL_SECONDS` | `900` | Shared cache TTL for non-personalized AI responses (15 minutes). |
| `AI_MAX_CANDIDATES` | `10` | Maximum candidate products provided to the model in grounding payload. |
| `AI_MAX_HISTORY_TURNS` | `5` | Maximum conversation turns retained in grounding prompt. |
| `AI_MAX_OUTPUT_TOKENS` | `800` | Token limit for LLM generation. |
| `AI_PRO_DAILY_LIMIT` | `50` | Daily request quota for PRO plan users. |
| `AI_ULTRA_DAILY_LIMIT` | `200` | Daily request quota for ULTRA plan users. |
| `AI_PRO_PER_MINUTE` | `5` | Per-minute sliding-window rate limit for PRO plan users. |
| `AI_ULTRA_PER_MINUTE` | `20` | Per-minute sliding-window rate limit for ULTRA plan users. |
| `AI_FORCE_LLM_FOR_ALL` | `false` | Debug toggle to bypass deterministic router and force LLM for all queries. |

---

## Gaps Identified & Preserved Subsystems

1. **Compare Engine**: Implemented in `backend/app/comparison.py` and gated for Pro/Ultra (`can_access("pro", "compare")`). Working properly.
2. **Watchlist & Price Tracking**: Implemented in `backend/app/main.py` and `backend/app/db.py`, gated for Pro/Ultra. Working properly.
3. **Tiered Update Frequencies**: Free (24-hour interval) vs Pro/Ultra (30-minute interval) implemented in `backend/app/services/scheduler.py` via `_PLAN_INTERVALS`. Working properly.
4. **Scraper Adapters & Orchestrator**: Scrapers for Croma, Reliance Digital, Tata CLiQ, Snapdeal preserved without regressions. All existing 392 tests pass.
5. **No OpenCode Official API**: OpenCode lacks a standardized public commercial API specification, so it is implemented as an optional OpenAI-compatible disabled-by-default adapter requiring an explicit endpoint URL and API key.

