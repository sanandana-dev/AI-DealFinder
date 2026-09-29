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
    myntra_enabled: bool = True
    ajio_enabled: bool = True
    meesho_enabled: bool = True

    # --- Admin Protection ---
    admin_api_key: str = ""

    # --- Security & Network ---
    cors_allowed_origins: str = "https://isroot.in,https://www.isroot.in,http://localhost:3000,http://127.0.0.1:3000,http://localhost:8000,http://127.0.0.1:8000,http://localhost:8001,http://127.0.0.1:8001,http://localhost:5500,http://127.0.0.1:5500,http://localhost:5501,http://127.0.0.1:5501"
    cors_origins: Optional[str] = None
    search_rate_limit_per_minute: int = 60

    @property
    def cors_origins_list(self) -> List[str]:
        raw = self.cors_origins if self.cors_origins is not None else self.cors_allowed_origins
        if not raw:
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]

    # --- Affiliate Program Configuration ---
    amazon_associate_tag: str = ""  # e.g. "dealfinder-21"
    flipkart_affiliate_id: str = ""  # future official program stub

    # --- AI Shopping Assistant & Gateway Settings ---
    ai_test_mode: bool = False
    ai_timeout_seconds: float = 12.0
    ai_max_retries_per_provider: int = 1
    ai_provider_cooldown_seconds: float = 60.0

    # 1. Groq (Primary Fast Provider)
    groq_api_key: str = ""
    groq_primary_model: str = "llama-3.3-70b-versatile"
    groq_fallback_model: str = "llama-3.1-8b-instant"

    # 2. NVIDIA (Reasoning Provider)
    nvidia_api_key: str = ""
    nvidia_primary_model: str = "meta/llama-3.3-70b-instruct"
    nvidia_fallback_model: str = "meta/llama-3.1-8b-instruct"
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"

    # 3. Gemini (Multimodal / Long Analysis Provider)
    gemini_api_key: str = ""
    gemini_primary_model: str = "gemini-2.5-flash"
    gemini_fallback_model: str = "gemini-1.5-flash"

    # 4. OpenRouter (Fallback / Multi-Model Safety Layer)
    openrouter_api_key: str = ""
    openrouter_primary_model: str = "meta-llama/llama-3.3-70b-instruct"
    openrouter_fallback_models: str = "meta-llama/llama-3.1-8b-instruct,mistralai/mistral-7b-instruct:free,google/gemini-2.0-flash-exp:free"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    # 5. OpenCode (Configurable / Isolated Adapter)
    opencode_api_key: str = ""
    opencode_primary_model: str = "opencode-default"
    opencode_fallback_model: str = "opencode-fallback"
    opencode_base_url: str = "https://api.opencode.ai/v1"

    # Backward-compatible provider fields
    primary_ai_provider: str = "groq"
    primary_ai_model: str = "llama-3.3-70b-versatile"
    fallback_ai_provider_1: str = "nvidia"
    fallback_ai_model_1: str = "meta/llama-3.3-70b-instruct"
    fallback_ai_provider_2: str = "gemini"
    fallback_ai_model_2: str = "gemini-2.5-flash"
    fallback_ai_provider_3: str = "openrouter"
    fallback_ai_model_3: str = "meta-llama/llama-3.3-70b-instruct"

    # Legacy Provider Credentials
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434/v1"

    # --- Virtual Try-On (VTON) Subsystem ---
    tryon_enabled: bool = False
    tryon_url_import_enabled: bool = False
    tryon_live_ar_enabled: bool = False
    tryon_provider: str = "fashn"
    tryon_provider_api_key: str = ""
    tryon_timeout_seconds: float = 60.0
    tryon_max_concurrent: int = 2
    tryon_max_upload_mb: int = 8
    tryon_result_ttl_minutes: int = 60
    tryon_person_ttl_minutes: int = 30
    tryon_daily_limit_per_session: int = 10
    tryon_global_daily_limit: int = 100
    tryon_allowed_fetch_hosts: str = ""

    # Legacy & Pipeline Support
    tryon_mode: str = "browser_only"  # "browser_only", "local_gpu", "remote_worker"
    tryon_weights_dir: str = "./weights/fashn-vton-1.5"
    tryon_device: str = "auto"  # "auto", "cuda", "cpu"
    tryon_max_queue_size: int = 15
    tryon_job_timeout_seconds: int = 90
    tryon_temp_storage_dir: str = "./scratch/tryon"
    tryon_retention_minutes: int = 15
    tryon_rate_limit_per_minute: int = 5
    tryon_enable_mock_inference: bool = False  # For test suites or mock GPU demonstration
    virtual_tryon_dev_mode: bool = True  # Development mode: bypasses Ultra subscription/login restrictions for local AR testing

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
    def tryon_allowed_hosts_list(self) -> List[str]:
        if not self.tryon_allowed_fetch_hosts:
            return []
        return [h.strip().lower() for h in self.tryon_allowed_fetch_hosts.split(",") if h.strip()]


settings = Settings()
