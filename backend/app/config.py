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

    # --- Database & Queue (PostgreSQL + Redis) ---
    database_url: str = "postgresql+asyncpg://dealfinder:dealfinder_dev_pw@localhost:5432/dealfinder"
    redis_url: str = "redis://localhost:6379/0"
    use_legacy_live_search: bool = False  # Feature flag during Phase 3 transition

    # --- Per-Domain Rate Limiting & Circuit Breakers ---
    domain_max_concurrency: int = 1
    domain_min_interval_seconds: float = 3.0
    domain_daily_budget: int = 500
    domain_pause_failure_threshold: int = 3
    domain_pause_window_seconds: int = 120

    # --- Browser Use / LLM Configuration (Default: free local Ollama) ---
    llm_provider: str = "ollama"  # ollama | openai | google | anthropic
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:14b"
    browser_use_max_steps: int = 8
    browser_use_timeout_seconds: int = 45

    @property
    def sync_database_url(self) -> str:
        """Return a synchronous SQLAlchemy URL for Alembic and CLI scripts."""
        url = self.database_url
        if url.startswith("postgresql+asyncpg://"):
            return url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
        if url.startswith("sqlite+aiosqlite://"):
            return url.replace("sqlite+aiosqlite://", "sqlite://", 1)
        return url

    @property
    def async_database_url(self) -> str:
        """Return an async SQLAlchemy URL for FastAPI and arq workers."""
        url = self.database_url
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+asyncpg://", 1)
        if url.startswith("postgresql+psycopg://"):
            return url.replace("postgresql+psycopg://", "postgresql+asyncpg://", 1)
        return url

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
    scheduler_enabled: Optional[bool] = False  # Dedicated worker owns scheduler by default; False in API process
    enable_web_scheduler: bool = True  # Starts APScheduler inside FastAPI web app process
    deal_scan_interval_minutes: int = 60  # interval between automated discovery scans (60 minutes)
    search_cache_ttl_minutes: int = 60  # TTL for search results cache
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
    search_rate_limit_per_minute: int = 240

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




settings = Settings()
