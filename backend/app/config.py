"""
All secrets and tunables live here, loaded from environment variables / a
.env file. Nothing in bot/, services/, or adapters/scrapers/ should read
os.environ directly — import `settings` from here instead, so there's one
place to see every knob the bot exposes.
"""
from __future__ import annotations

from typing import List, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Telegram ---
    telegram_bot_token: str = ""
    telegram_chat_ids: str = ""  # comma-separated chat/channel ids to broadcast to

    # --- Scraping behaviour ---
    scrape_timeout_seconds: float = 15.0
    interactive_scraper_timeout_seconds: float = 9.0  # 8-10s per-retailer grace window for interactive search
    scrape_min_delay_seconds: float = 0.5
    scrape_max_delay_seconds: float = 1.5
    scrape_cache_ttl_hours: float = 1.0  # fallback general TTL
    interactive_cache_ttl_minutes: int = 15  # For user-facing searches: balances speed vs freshness
    scheduled_cache_ttl_minutes: int = 2  # For background scanner: ensures fresh retailer data

    # --- DesiDime Feed / Caching ---
    desidime_feed_url: str = "https://www.desidime.com/deals"
    desidime_cache_ttl_minutes: int = 15
    desidime_min_interval_seconds: float = 5.0

    # --- Automated Scheduler ---
    run_scheduler: bool = True  # Backward-compatible toggle
    scheduler_enabled: Optional[bool] = None  # Explicit override: if set, overrides run_scheduler
    deal_scan_interval_minutes: int = 10  # interval between automated discovery scans
    daily_scan_hour: int = 9
    daily_scan_minute: int = 0
    scheduler_timezone: str = "Asia/Kolkata"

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
    myntra_enabled: bool = False
    meesho_enabled: bool = False

    # --- Admin Protection ---
    admin_api_key: str = ""

    # --- Affiliate Program Configuration ---
    amazon_associate_tag: str = ""  # e.g. "dealfinder-21"
    flipkart_affiliate_id: str = ""  # future official program stub

    # --- AI Shopping Assistant & Gateway Settings ---
    primary_ai_provider: str = "openai"
    primary_ai_model: str = "gpt-4o-mini"

    fallback_ai_provider_1: str = "gemini"
    fallback_ai_model_1: str = "gemini-1.5-flash"

    fallback_ai_provider_2: str = "groq"
    fallback_ai_model_2: str = "llama-3.1-70b-versatile"

    fallback_ai_provider_3: str = "mock"
    fallback_ai_model_3: str = "dealfinder-mock-v1"

    ai_timeout_seconds: float = 12.0
    ai_max_retries_per_provider: int = 1

    # Provider Credentials (loaded via env, never hardcoded)
    openai_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    anthropic_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434/v1"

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
