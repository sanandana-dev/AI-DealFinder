"""
All secrets and tunables live here, loaded from environment variables / a
.env file. Nothing in bot/, services/, or adapters/scrapers/ should read
os.environ directly — import `settings` from here instead, so there's one
place to see every knob the bot exposes.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

try:
    from dotenv import load_dotenv
    _app_dir = Path(__file__).resolve().parent
    _backend_dir = _app_dir.parent
    _root_dir = _backend_dir.parent
    load_dotenv(_root_dir / ".env")
    load_dotenv(_backend_dir / ".env")
    load_dotenv(".env")
    load_dotenv("../.env")
except Exception:
    pass

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env", str(Path(__file__).resolve().parent.parent / ".env"), str(Path(__file__).resolve().parent.parent.parent / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Telegram ---
    telegram_bot_token: str = ""
    telegram_chat_ids: str = ""  # comma-separated chat/channel ids to broadcast to

    # --- Scraping behaviour ---
    scrape_timeout_seconds: float = 10.0
    adapter_timeout_seconds: float = 12.0
    scraper_user_agent: str = "DealFinderBot/1.0 (+https://dealfinder.local/bot; contact@dealfinder.local)"
    interactive_scraper_timeout_seconds: float = 9.0  # 8-10s per-retailer grace window for interactive search
    adapter_search_timeout_seconds: float = 12.0
    scrape_min_delay_seconds: float = 0.5
    scrape_max_delay_seconds: float = 1.5
    scrape_cache_ttl_hours: float = 1.0  # fallback general TTL
    interactive_cache_ttl_minutes: int = 15  # For user-facing searches: balances speed vs freshness
    scheduled_cache_ttl_minutes: int = 2  # For background scanner: ensures fresh retailer data
    pool_cache_ttl_minutes: int = 30
    obs_dedup_minutes: int = 30
    min_history_days_for_verdict: int = 7
    history_min_distinct_days: int = 7
    history_min_points: int = 5
    deal_max_age_hours: int = 24
    cheaper_factor: float = 0.85
    chat_session_ttl_hours: int = 24
    scheduler_in_api: bool = False
    default_tier: str = "free"
    pro_api_keys: str = ""
    ultra_api_keys: str = ""
    telegram_ultra_ids: str = ""

    # --- LLM Client Settings ---
    llm_enabled: bool = True
    llm_provider: str = ""
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_seconds: float = 6.0

    # --- Deal Investigation & Intelligence ---
    investigation_enabled: bool = True
    investigation_pdp_timeout_seconds: float = 12.0
    investigation_store_timeout_seconds: float = 12.0
    investigation_overall_deadline_seconds: float = 25.0
    investigation_cache_ttl_minutes: int = 30
    investigation_rate_limit_per_minute: int = 10

    # --- DesiDime Feed / Caching ---
    desidime_feed_url: str = "https://www.desidime.com/deals"
    desidime_cache_ttl_minutes: int = 15
    desidime_min_interval_seconds: float = 5.0

    # --- Automated Scheduler ---
    run_scheduler: bool = True  # Backward-compatible toggle
    scheduler_enabled: Optional[bool] = None  # Explicit override: if set, overrides run_scheduler
    deal_scan_interval_minutes: int = 30  # interval between automated discovery scans (PRO: 30 minutes)
    daily_scan_hour: int = 9
    daily_scan_minute: int = 0
    scheduler_timezone: str = "Asia/Kolkata"
    # Dedicated worker heartbeat cadence + staleness window. A worker is
    # considered ONLINE only while its heartbeat is fresher than this window.
    worker_heartbeat_interval_seconds: int = 10
    worker_stale_heartbeat_seconds: int = 90

    # Queries the scan actively searches for, in addition to whatever
    # the deal-feed adapter surfaces on its own. Comma-separated.
    watched_queries: str = "iPhone 16,gaming laptop,wireless headphones,smart tv"

    # --- Category Scanning ---
    category_matrix_path: str = "app/category_matrix.json"
    queries_per_category_per_cycle: int = 1
    max_concurrent_adapter_requests: int = 4

    # --- Circuit Breaker ---
    circuit_breaker_failure_threshold: int = 3
    circuit_breaker_cooldown_minutes: int = 5

    # --- Deal Alerts & Deduplication ---
    min_deal_score_to_store: float = 0.0
    min_verified_discount_to_store: float = 0.0
    min_verified_discount_to_publish: float = 30.0
    min_discount_pct_for_alert: float = 30.0  # minimum verified/displayed discount %
    min_deal_score_for_alert: float = 80.0
    dedup_price_change_threshold_pct: float = 3.0  # minimum % price drop to re-alert an existing product
    max_deals_per_broadcast: int = 8

    # --- Store Adapters Enabled ---
    croma_enabled: bool = True
    reliance_digital_enabled: bool = True
    tatacliq_enabled: bool = True
    snapdeal_enabled: bool = True
    myntra_enabled: bool = True
    ajio_enabled: bool = True
    meesho_enabled: bool = True

    # --- Admin Protection ---
    admin_api_key: str = ""

    # --- Authentication & Testing Bypass ---
    app_env: str = "development"
    auth_required: bool = False  # Development/testing bypass: False disables login requirement for immediate testing
    demo_auth_enabled: bool = True
    auth_secret: str = "dealfinder_demo_secret_key_direct_switch_2026"

    # --- Security & Network ---
    cors_allowed_origins: str = "https://isroot.in,https://www.isroot.in,http://localhost:3000,http://127.0.0.1:3000,http://localhost:8000,http://127.0.0.1:8000,http://localhost:8001,http://127.0.0.1:8001,http://localhost:5500,http://127.0.0.1:5500,http://localhost:5501,http://127.0.0.1:5501"
    cors_origins: Optional[str] = None
    search_rate_limit_per_minute: int = 60

    @property
    def cors_origins_list(self) -> List[str]:
        raw = self.cors_origins if self.cors_origins is not None else self.cors_allowed_origins
        if not raw:
            return [
                "http://localhost:8000",
                "http://127.0.0.1:8000",
                "http://localhost:3000",
                "http://127.0.0.1:3000",
                "http://localhost:5500",
                "http://127.0.0.1:5500",
            ]
        return [o.strip() for o in raw.split(",") if o.strip()]

    # --- Affiliate Program Configuration ---
    amazon_associate_tag: str = ""  # e.g. "dealfinder-21"
    flipkart_affiliate_id: str = ""  # future official program stub

    # --- AI Shopping Assistant & Gateway Settings ---
    ai_test_mode: bool = False
    ai_timeout_seconds: float = 12.0
    ai_max_retries_per_provider: int = 1
    ai_provider_cooldown_seconds: float = 60.0

    # 1. Groq (Primary Fast Provider - Verified Active Models)
    groq_api_key: str = ""
    groq_primary_model: str = "meta-llama/llama-4-scout-17b-16e-instruct"
    groq_fallback_model: str = "qwen/qwen3.6-27b"

    # 2. NVIDIA (Reasoning Provider - Verified Active Models)
    nvidia_api_key: str = ""
    nvidia_primary_model: str = "meta/llama-3.3-70b-instruct"
    nvidia_fallback_model: str = "meta/llama-3.1-8b-instruct"
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"

    # 3. Gemini (Multimodal / Long Analysis Provider - Verified Active Models)
    gemini_api_key: str = ""
    gemini_primary_model: str = "gemini-2.5-flash"
    gemini_fallback_model: str = "gemini-1.5-flash"

    # 4. OpenRouter (Fallback / Multi-Model Safety Layer - Verified Active Models)
    openrouter_api_key: str = ""
    openrouter_primary_model: str = "openrouter/free"
    openrouter_fallback_models: str = "google/gemma-4-31b-it:free,qwen/qwen3.8-27b:free,nvidia/nemotron-3.5-lightning:free"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    # 5. OpenCode (Configurable / Isolated Adapter)
    opencode_api_key: str = ""
    opencode_primary_model: str = "opencode-default"
    opencode_fallback_model: str = "opencode-fallback"
    opencode_base_url: str = "https://api.opencode.ai/v1"

    # Backward-compatible provider fields
    primary_ai_provider: str = "groq"
    primary_ai_model: str = "meta-llama/llama-4-scout-17b-16e-instruct"
    fallback_ai_provider_1: str = "nvidia"
    fallback_ai_model_1: str = "meta/llama-3.3-70b-instruct"
    fallback_ai_provider_2: str = "gemini"
    fallback_ai_model_2: str = "gemini-2.5-flash"
    fallback_ai_provider_3: str = "openrouter"
    fallback_ai_model_3: str = "openrouter/free"

    # Optional Local / Self-Hosted Providers (OpenAI REMOVED)
    anthropic_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434/v1"

    # --- Self-Hosted Qwen3-8B GPU Provider ---
    # Configure via environment variables only; never commit real URLs.
    # SELF_HOSTED_QWEN_ROLE: "primary" | "fallback" (default: primary)
    self_hosted_qwen_enabled: bool = True
    self_hosted_qwen_base_url: str = ""
    self_hosted_qwen_timeout_seconds: float = 60.0
    self_hosted_qwen_role: str = "primary"   # "primary" | "fallback"

    # Gateway Architecture Tunables (Step 5, 6, 7, 8)
    ai_provider_order: str = "self_hosted_qwen,nvidia,groq,openrouter,opencode"
    ai_global_concurrency: int = 10
    ai_nvidia_concurrency: int = 5
    ai_groq_concurrency: int = 5
    ai_openrouter_concurrency: int = 5
    ai_opencode_concurrency: int = 3
    ai_per_user_inflight: int = 2
    ai_queue_max_wait_seconds: float = 10.0
    ai_queue_max_depth: int = 20
    ai_request_deadline_seconds: float = 30.0
    ai_cache_ttl_seconds: int = 900
    ai_force_llm_for_all: bool = False
    ai_max_candidates: int = 10
    ai_max_history_turns: int = 5
    ai_max_output_tokens: int = 800

    # Plan Quotas (Tune before production)
    ai_pro_daily_limit: int = 50
    ai_ultra_daily_limit: int = 200
    ai_pro_per_minute: int = 5
    ai_ultra_per_minute: int = 20


    @property
    def chat_id_list(self) -> List[int]:
        out = []
        for part in self.telegram_chat_ids.split(","):
            part = part.strip()
            if part:
                try:
                    out.append(int(part))
                except ValueError:
                    continue
        return out

    @property
    def watched_query_list(self) -> List[str]:
        return [q.strip() for q in self.watched_queries.split(",") if q.strip()]

    @property
    def is_scheduler_enabled(self) -> bool:
        if self.scheduler_enabled is not None:
            return self.scheduler_enabled
        return self.run_scheduler

    @property
    def openrouter_fallback_model_list(self) -> List[str]:
        return [m.strip() for m in self.openrouter_fallback_models.split(",") if m.strip()]

    @property
    def ai_provider_order_list(self) -> List[str]:
        return [p.strip().lower() for p in self.ai_provider_order.split(",") if p.strip()]



settings = Settings()
