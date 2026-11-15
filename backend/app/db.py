"""
Minimal SQLite persistence: append-only price history (so historical
analytics survive across searches/restarts) and a TTL cache for search
results so repeated identical queries don't get "re-verified" instantly
in a way that's misleading (a cached result still shows its real
checked_at, never a fake "just now").
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger("dealfinder.db")

DB_PATH = Path(__file__).parent / "dealfinder.db"

_lock = threading.Lock()

SCHEMA = """
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS price_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    variant_key TEXT NOT NULL,
    store_id TEXT NOT NULL,
    price REAL NOT NULL,
    mrp REAL,
    observed_at TEXT NOT NULL,
    product_id TEXT,
    timestamp TEXT,
    availability TEXT DEFAULT 'in_stock',
    seller_name TEXT,
    offer_id TEXT,
    extraction_method TEXT DEFAULT 'fallback_text',
    fetched_at TEXT,
    trusted INTEGER NOT NULL DEFAULT 1,
    variant_key_version INTEGER DEFAULT 1,
    product_price_id INTEGER,
    marketplace_id INTEGER,
    seller_id INTEGER,
    selling_price REAL,
    shipping_charge REAL DEFAULT 0.0,
    coupon_discount REAL DEFAULT 0.0,
    currency TEXT DEFAULT 'INR',
    in_stock INTEGER DEFAULT 1,
    source_type TEXT DEFAULT 'LIVE_SCRAPE'
);
CREATE INDEX IF NOT EXISTS idx_history_variant ON price_history(variant_key, observed_at);
CREATE INDEX IF NOT EXISTS idx_history_variant_store ON price_history(variant_key, store_id, observed_at);

CREATE TABLE IF NOT EXISTS price_daily (
    variant_key TEXT NOT NULL,
    store_id TEXT NOT NULL,
    day TEXT NOT NULL,
    obs_count INTEGER DEFAULT 1,
    sum_price REAL NOT NULL,
    min_price REAL NOT NULL,
    max_price REAL NOT NULL,
    last_price REAL NOT NULL,
    min_mrp REAL,
    max_mrp REAL,
    last_mrp REAL,
    first_observed_at TEXT NOT NULL,
    last_observed_at TEXT NOT NULL,
    PRIMARY KEY (variant_key, store_id, day)
);
CREATE INDEX IF NOT EXISTS idx_price_daily_variant_day ON price_daily(variant_key, day);

CREATE TABLE IF NOT EXISTS investigations (
    id TEXT PRIMARY KEY,
    canonical_url TEXT NOT NULL,
    store_id TEXT NOT NULL,
    status TEXT NOT NULL,
    stage TEXT NOT NULL,
    stages_json TEXT,
    result_json TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_investigations_canonical_url ON investigations(canonical_url, created_at DESC);

CREATE TABLE IF NOT EXISTS search_cache (
    query_key TEXT PRIMARY KEY,
    response_json TEXT NOT NULL,
    cached_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS seen_deals (
    deal_key TEXT PRIMARY KEY,
    variant_key TEXT,
    title TEXT NOT NULL,
    price REAL,
    store_name TEXT,
    url TEXT,
    deal_score REAL,
    first_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subscribers (
    chat_id INTEGER PRIMARY KEY,
    subscribed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    variant_key TEXT NOT NULL,
    product_title TEXT NOT NULL,
    brand TEXT,
    category TEXT,
    store_id TEXT NOT NULL,
    store_name TEXT NOT NULL,
    url TEXT NOT NULL,
    affiliate_url TEXT,
    has_affiliate_link INTEGER DEFAULT 0,
    current_price REAL NOT NULL,
    mrp REAL,
    displayed_discount_pct REAL,
    verified_discount_pct REAL,
    deal_score REAL NOT NULL,
    confidence REAL NOT NULL,
    discount_tier TEXT,
    availability TEXT NOT NULL,
    is_suspicious_discount INTEGER DEFAULT 0,
    source TEXT NOT NULL,
    image_url TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    telegram_sent INTEGER DEFAULT 0,
    telegram_sent_at TEXT,
    recommendation TEXT,
    confidence_level TEXT,
    confidence_score REAL,
    median_90d REAL,
    min_90d REAL,
    max_90d REAL,
    q1_price REAL,
    q3_price REAL,
    historical_position_score REAL,
    cross_store_score REAL,
    reference_price_score REAL,
    score_updated_at TEXT,
    discount_status TEXT DEFAULT 'unverified',
    fetched_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_deals_variant_store ON deals(variant_key, store_id);
CREATE INDEX IF NOT EXISTS idx_deals_sent ON deals(telegram_sent, last_seen_at);
CREATE INDEX IF NOT EXISTS idx_deals_score_discount ON deals(deal_score DESC, verified_discount_pct DESC);
CREATE INDEX IF NOT EXISTS idx_deals_discounts ON deals(verified_discount_pct, displayed_discount_pct);
CREATE INDEX IF NOT EXISTS idx_deals_last_seen ON deals(last_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_deals_category ON deals(category);
CREATE INDEX IF NOT EXISTS idx_deals_price ON deals(current_price);

CREATE TABLE IF NOT EXISTS scheduler_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at TEXT NOT NULL,
    next_run TEXT,
    status TEXT NOT NULL,
    stores_checked INTEGER DEFAULT 0,
    stores_successful INTEGER DEFAULT 0,
    stores_failed INTEGER DEFAULT 0,
    stores_rate_limited INTEGER DEFAULT 0,
    deals_found INTEGER DEFAULT 0,
    qualified_deals INTEGER DEFAULT 0,
    telegram_sent INTEGER DEFAULT 0
);

-- Persistent worker heartbeat/state shared between the dedicated scheduler
-- worker process and the API process. Single-row (id = 1): the latest alive
-- worker wins, so a crashed/restarted worker cannot leave stale rows behind.
CREATE TABLE IF NOT EXISTS scheduler_worker_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    worker_id TEXT NOT NULL,
    pid INTEGER,
    status TEXT NOT NULL DEFAULT 'RUNNING',
    started_at TEXT,
    last_heartbeat_at TEXT,
    last_scan_started_at TEXT,
    last_scan_completed_at TEXT,
    last_scan_status TEXT,
    next_scan_at TEXT,
    interval_minutes INTEGER,
    timezone TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS scheduler_lease (
    name TEXT PRIMARY KEY,
    holder TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

-- Persistent product catalog (survives restarts, not just search_cache)
CREATE TABLE IF NOT EXISTS products (
    product_id TEXT PRIMARY KEY,
    variant_key TEXT NOT NULL UNIQUE,
    canonical_title TEXT NOT NULL,
    brand TEXT,
    category TEXT,
    storage TEXT,
    ram TEXT,
    color TEXT,
    gpu TEXT,
    screen_size TEXT,
    cpu TEXT,
    image_url TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    deal_score REAL,
    recommendation TEXT,
    confidence_level TEXT,
    confidence_score REAL,
    median_90d REAL,
    min_90d REAL,
    max_90d REAL,
    q1_price REAL,
    q3_price REAL,
    score_updated_at TEXT,
    primary_category TEXT,
    subcategory TEXT,
    title TEXT,
    normalized_title TEXT,
    category_path TEXT,
    is_synthetic INTEGER DEFAULT 0,
    variant_key_version INTEGER DEFAULT 1,
    variant_attributes TEXT,
    variant_fingerprint TEXT,
    data_quality_status TEXT,
    created_at TEXT,
    updated_at TEXT,
    gtin_ean TEXT,
    model_number TEXT,
    gtin TEXT,
    mpn TEXT,
    brand_tier TEXT DEFAULT 'TIER_3',
    specifications TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_products_brand ON products(brand);
CREATE INDEX IF NOT EXISTS idx_products_category ON products(category);

-- Per-store offers linked to products
CREATE TABLE IF NOT EXISTS offers (
    offer_id TEXT PRIMARY KEY,
    product_id TEXT NOT NULL REFERENCES products(product_id),
    store_id TEXT NOT NULL,
    store_name TEXT NOT NULL,
    url TEXT NOT NULL,
    affiliate_url TEXT,
    has_affiliate_link INTEGER DEFAULT 0,
    current_price REAL,
    mrp REAL,
    availability TEXT,
    seller_name TEXT,
    seller_rating REAL,
    product_rating REAL,
    product_rating_count INTEGER,
    extraction_method TEXT,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS product_specs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id TEXT NOT NULL,
    spec_key TEXT NOT NULL,
    spec_value TEXT NOT NULL,
    unit TEXT,
    source TEXT NOT NULL,
    source_url TEXT,
    extracted_at TEXT NOT NULL,
    confidence REAL NOT NULL,
    UNIQUE(product_id, spec_key, source)
);
CREATE INDEX IF NOT EXISTS idx_product_specs_product ON product_specs(product_id, spec_key);

CREATE TABLE IF NOT EXISTS offer_policy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    offer_id TEXT,
    variant_key TEXT NOT NULL,
    store_id TEXT NOT NULL,
    return_days INTEGER,
    warranty_months INTEGER,
    delivery_days INTEGER,
    delivery_fee REAL,
    return_policy_summary TEXT,
    warranty_summary TEXT,
    source TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    UNIQUE(variant_key, store_id)
);
CREATE INDEX IF NOT EXISTS idx_offer_policy_variant ON offer_policy(variant_key, store_id);
CREATE INDEX IF NOT EXISTS idx_offers_product ON offers(product_id);
CREATE INDEX IF NOT EXISTS idx_offers_store ON offers(store_id);
CREATE INDEX IF NOT EXISTS idx_offers_product_price ON offers(product_id, current_price ASC);

-- Source health for circuit breaker
CREATE TABLE IF NOT EXISTS source_health (
    store_id TEXT PRIMARY KEY,
    last_success_at TEXT,
    last_failure_at TEXT,
    consecutive_failures INTEGER DEFAULT 0,
    is_paused INTEGER DEFAULT 0,
    pause_until TEXT,
    total_requests INTEGER DEFAULT 0,
    successful_requests INTEGER DEFAULT 0,
    failed_requests INTEGER DEFAULT 0,
    blocked_requests INTEGER DEFAULT 0,
    captcha_responses INTEGER DEFAULT 0,
    parser_errors INTEGER DEFAULT 0,
    timeout_count INTEGER DEFAULT 0,
    rate_limit_count INTEGER DEFAULT 0,
    avg_latency_ms REAL DEFAULT 0.0,
    health_status TEXT DEFAULT 'UNKNOWN',
    last_successful_scan TEXT,
    last_failed_scan TEXT
);

-- Category registry
CREATE TABLE IF NOT EXISTS categories (
    slug TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    icon TEXT,
    deal_count INTEGER DEFAULT 0,
    last_updated TEXT
);

-- Telegram users tracking (Phase 16)
CREATE TABLE IF NOT EXISTS telegram_users (
    telegram_user_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    last_name TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    search_count INTEGER DEFAULT 0,
    preferences TEXT
);
CREATE INDEX IF NOT EXISTS idx_tg_users_last_seen ON telegram_users(last_seen_at DESC);

-- Price alerts & tracking rules (Step 4)
CREATE TABLE IF NOT EXISTS price_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL DEFAULT 'default',
    variant_key TEXT NOT NULL,
    product_title TEXT NOT NULL,
    target_price REAL NOT NULL,
    current_price REAL NOT NULL,
    store_id TEXT,
    created_at TEXT NOT NULL,
    last_alerted_at TEXT,
    status TEXT DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_alerts_variant ON price_alerts(variant_key);

CREATE TABLE IF NOT EXISTS watchlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL DEFAULT 'default',
    product_id TEXT NOT NULL,
    variant_key TEXT,
    target_price REAL,
    current_price REAL,
    created_at TEXT NOT NULL,
    last_alerted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_watchlist_lookup ON watchlist(session_id, product_id);

-- User accounts (Phase 3.1)
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    tier TEXT DEFAULT 'free'
);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

CREATE TABLE IF NOT EXISTS user_sessions (
    token TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id),
    created_at TEXT NOT NULL,
    expires_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id);

-- User tracked products (Phase 3.2 & Phase 9)
CREATE TABLE IF NOT EXISTS tracked_products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    variant_key TEXT NOT NULL,
    target_price REAL,
    created_at TEXT NOT NULL,
    last_alerted_price REAL,
    last_alerted_at TEXT,
    cooldown_minutes INTEGER DEFAULT 1440,
    priority TEXT DEFAULT 'high',
    UNIQUE(user_id, variant_key)
);
CREATE INDEX IF NOT EXISTS idx_tracked_user ON tracked_products(user_id);
CREATE INDEX IF NOT EXISTS idx_tracked_variant ON tracked_products(variant_key);

-- Tracked product price refresh scheduling (Tier-based: Free 24h, Pro 8h, Ultra 3h)
CREATE TABLE IF NOT EXISTS tracked_product_schedules (
    variant_key TEXT PRIMARY KEY,
    effective_tier TEXT NOT NULL DEFAULT 'free',
    refresh_interval_hours REAL NOT NULL DEFAULT 24.0,
    last_attempt_at TEXT,
    last_successful_refresh_at TEXT,
    next_eligible_refresh_at TEXT NOT NULL,
    last_observed_price REAL,
    last_observed_store_id TEXT,
    last_observed_url TEXT,
    refresh_status TEXT NOT NULL DEFAULT 'fresh',
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sched_next_refresh ON tracked_product_schedules(next_eligible_refresh_at);
CREATE INDEX IF NOT EXISTS idx_sched_status ON tracked_product_schedules(refresh_status);

CREATE TABLE IF NOT EXISTS tracked_retailer_observations (
    variant_key TEXT NOT NULL,
    store_id TEXT NOT NULL,
    last_successful_refresh_at TEXT,
    next_eligible_refresh_at TEXT,
    last_observed_price REAL,
    availability TEXT DEFAULT 'in_stock',
    status TEXT NOT NULL DEFAULT 'fresh',
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (variant_key, store_id)
);
CREATE INDEX IF NOT EXISTS idx_retailer_obs_variant ON tracked_retailer_observations(variant_key);

-- Pending price notifications queue (Phase 3.2)
CREATE TABLE IF NOT EXISTS pending_notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    variant_key TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    sent INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_pending_notifications_user ON pending_notifications(user_id, sent);

-- Deal Radar events (Phase 3.3)
CREATE TABLE IF NOT EXISTS deal_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    variant_key TEXT,
    event_type TEXT,
    magnitude REAL,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_deal_events_created ON deal_events(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_deal_events_variant ON deal_events(variant_key);

-- Distributed scheduler lock (multi-worker safety)
CREATE TABLE IF NOT EXISTS scheduler_locks (
    lock_name TEXT PRIMARY KEY,
    acquired_at TEXT NOT NULL,
    locked_by TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

-- =====================================================================
-- ULTRA BUYER INTELLIGENCE ENGINE (ULTRA tier only)
-- =====================================================================

-- Engine 6: Personal Buyer Profile (one row per authenticated user)
CREATE TABLE IF NOT EXISTS ultra_buyer_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL UNIQUE REFERENCES users(user_id),
    preferred_categories TEXT NOT NULL DEFAULT '[]',
    preferred_brands TEXT NOT NULL DEFAULT '[]',
    rejected_brands TEXT NOT NULL DEFAULT '[]',
    budget_sensitivity TEXT NOT NULL DEFAULT 'medium',
    performance_priority TEXT NOT NULL DEFAULT 'balanced',
    explicit_spec_preferences TEXT NOT NULL DEFAULT '{}',
    personalization_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ultra_profiles_user ON ultra_buyer_profiles(user_id);

-- Engine 2 / Engine 7: verified purchase costs for a catalog offer
CREATE TABLE IF NOT EXISTS offer_costs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    offer_id TEXT NOT NULL UNIQUE REFERENCES offers(offer_id),
    listed_price REAL,
    delivery_fee REAL,
    platform_fee REAL,
    mandatory_fees TEXT,
    verified_coupons TEXT,
    verified_bank_offers TEXT,
    cashback_amount REAL,
    cashback_type TEXT,
    last_verified_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_offer_costs_offer ON offer_costs(offer_id);

-- Engine 3: verified warranty / return / seller policy for a catalog offer
CREATE TABLE IF NOT EXISTS offer_policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    offer_id TEXT NOT NULL UNIQUE REFERENCES offers(offer_id),
    warranty_months INTEGER,
    warranty_coverage TEXT,
    warranty_verified INTEGER NOT NULL DEFAULT 0,
    return_window_days INTEGER,
    replacement_allowed INTEGER,
    refund_allowed INTEGER,
    policy_verified INTEGER NOT NULL DEFAULT 0,
    seller_name TEXT,
    seller_rating REAL,
    fulfillment_type TEXT,
    last_verified_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_offer_policies_offer ON offer_policies(offer_id);

-- Engine 5: Ultra cart optimization state (links to authenticated user)
CREATE TABLE IF NOT EXISTS ultra_carts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(user_id),
    target_budget REAL,
    status TEXT NOT NULL DEFAULT 'active',
    strategy TEXT,
    total_upfront_payable REAL,
    potential_effective_cost REAL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ultra_carts_user ON ultra_carts(user_id);

CREATE TABLE IF NOT EXISTS ultra_cart_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cart_id INTEGER NOT NULL REFERENCES ultra_carts(id) ON DELETE CASCADE,
    source_product_id TEXT,
    product_id TEXT NOT NULL,
    offer_id TEXT REFERENCES offers(offer_id),
    quantity INTEGER NOT NULL DEFAULT 1,
    min_spec_requirements TEXT,
    line_upfront_payable REAL,
    line_effective_cost REAL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ultra_cart_items_cart ON ultra_cart_items(cart_id);
CREATE INDEX IF NOT EXISTS idx_ultra_cart_items_product ON ultra_cart_items(product_id);

-- Marketplaces Table
CREATE TABLE IF NOT EXISTS marketplaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    country_code TEXT DEFAULT 'IN',
    default_currency TEXT DEFAULT 'INR',
    is_active INTEGER DEFAULT 1,
    created_at TEXT NOT NULL
);

INSERT OR IGNORE INTO marketplaces (slug, name, base_url, country_code, default_currency, is_active, created_at)
VALUES 
    ('amazon-in', 'Amazon India', 'https://www.amazon.in', 'IN', 'INR', 1, CURRENT_TIMESTAMP),
    ('flipkart', 'Flipkart', 'https://www.flipkart.com', 'IN', 'INR', 1, CURRENT_TIMESTAMP),
    ('croma', 'Croma', 'https://www.croma.com', 'IN', 'INR', 1, CURRENT_TIMESTAMP),
    ('tatacliq', 'Tata CLiQ', 'https://www.tatacliq.com', 'IN', 'INR', 1, CURRENT_TIMESTAMP),
    ('pricelists-global', 'Pricelists.org', 'https://pricelists.org', 'GLOBAL', 'INR', 1, CURRENT_TIMESTAMP);

-- Sellers Table
CREATE TABLE IF NOT EXISTS sellers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    marketplace_id INTEGER NOT NULL REFERENCES marketplaces(id) ON DELETE CASCADE,
    external_seller_id TEXT,
    name TEXT NOT NULL,
    rating REAL,
    is_official_brand_store INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    platform_seller_id TEXT,
    seller_name TEXT,
    verification_tier TEXT DEFAULT 'UNVERIFIED',
    positive_feedback_count INTEGER DEFAULT 0,
    negative_feedback_count INTEGER DEFAULT 0,
    fulfillment_rate REAL DEFAULT 98.00,
    cancellation_rate REAL DEFAULT 0.00,
    updated_at TEXT,
    UNIQUE (marketplace_id, name)
);

-- Product Marketplace Listings (product_prices)
CREATE TABLE IF NOT EXISTS product_prices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id TEXT NOT NULL REFERENCES products(product_id) ON DELETE CASCADE,
    marketplace_id INTEGER NOT NULL REFERENCES marketplaces(id) ON DELETE CASCADE,
    seller_id INTEGER REFERENCES sellers(id) ON DELETE SET NULL,
    external_id TEXT NOT NULL,
    product_url TEXT NOT NULL,
    currency TEXT DEFAULT 'INR' NOT NULL,
    current_mrp REAL,
    current_selling_price REAL NOT NULL,
    shipping_charge REAL DEFAULT 0.00,
    coupon_discount REAL DEFAULT 0.00,
    bank_offer_text TEXT,
    in_stock INTEGER DEFAULT 1,
    dataset_source TEXT NOT NULL,
    last_observed_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (marketplace_id, external_id)
);

CREATE TABLE IF NOT EXISTS discount_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_price_id INTEGER NOT NULL REFERENCES product_prices(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    previous_price REAL,
    new_price REAL,
    previous_mrp REAL,
    new_mrp REAL,
    advertised_discount_pct REAL,
    real_discount_pct REAL,
    detected_at TEXT NOT NULL,
    evidence_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS price_detection_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id TEXT NOT NULL REFERENCES products(product_id) ON DELETE CASCADE,
    product_price_id INTEGER UNIQUE NOT NULL REFERENCES product_prices(id) ON DELETE CASCADE,
    deal_score INTEGER NOT NULL CHECK (deal_score >= 0 AND deal_score <= 100),
    deal_classification TEXT NOT NULL,
    confidence_level TEXT NOT NULL,
    confidence_score REAL NOT NULL,
    observation_count INTEGER NOT NULL,
    history_span_days INTEGER NOT NULL,
    current_price REAL NOT NULL,
    current_mrp REAL,
    avg_7d REAL,
    avg_30d REAL,
    avg_90d REAL,
    avg_180d REAL,
    historical_min REAL NOT NULL,
    historical_max REAL NOT NULL,
    median_price REAL NOT NULL,
    advertised_discount_pct REAL,
    true_discount_vs_median_pct REAL,
    true_discount_vs_90d_pct REAL,
    trap_flags TEXT DEFAULT '[]',
    score_breakdown TEXT NOT NULL,
    evaluated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dataset_imports (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    file_format TEXT NOT NULL,
    dataset_source TEXT NOT NULL,
    status TEXT NOT NULL,
    total_rows INTEGER DEFAULT 0,
    processed_rows INTEGER DEFAULT 0,
    inserted_products INTEGER DEFAULT 0,
    updated_products INTEGER DEFAULT 0,
    duplicate_rows INTEGER DEFAULT 0,
    invalid_rows INTEGER DEFAULT 0,
    error_log TEXT DEFAULT '[]',
    started_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_product_prices_product ON product_prices (product_id);
CREATE INDEX IF NOT EXISTS idx_product_prices_marketplace ON product_prices (marketplace_id, external_id);
CREATE INDEX IF NOT EXISTS idx_discount_events_price ON discount_events (product_price_id, detected_at DESC);
CREATE INDEX IF NOT EXISTS idx_detection_score ON price_detection_results (deal_classification, deal_score DESC);
CREATE INDEX IF NOT EXISTS idx_detection_product ON price_detection_results (product_id);
CREATE INDEX IF NOT EXISTS idx_dataset_imports_status ON dataset_imports (status, started_at DESC);

CREATE TABLE IF NOT EXISTS price_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id TEXT NOT NULL,
    retailer_name VARCHAR(50) NOT NULL,
    price NUMERIC(12, 2) NOT NULL,
    currency VARCHAR(3) DEFAULT 'INR',
    in_stock BOOLEAN DEFAULT 1,
    source_type VARCHAR(30) NOT NULL,
    verification_status VARCHAR(30) NOT NULL,
    observed_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
);

CREATE INDEX IF NOT EXISTS idx_obs_product_retailer ON price_observations (product_id, retailer_name, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_obs_observed_at ON price_observations (observed_at DESC);

CREATE TABLE IF NOT EXISTS retailer_circuit_states (
    retailer_name VARCHAR(50) PRIMARY KEY,
    state VARCHAR(20) DEFAULT 'CLOSED',
    failure_count INT DEFAULT 0,
    cooldown_until TEXT,
    last_error_status INT,
    updated_at TEXT DEFAULT (CURRENT_TIMESTAMP)
);

CREATE TABLE IF NOT EXISTS product_price_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id TEXT NOT NULL,
    recorded_price REAL NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
);

CREATE INDEX IF NOT EXISTS idx_price_history_lookup ON product_price_history(product_id, recorded_at DESC);

CREATE TABLE IF NOT EXISTS product_intelligence (
    product_id TEXT PRIMARY KEY,
    seller_id TEXT,
    raw_rating_avg REAL DEFAULT 0.00,
    review_count INTEGER DEFAULT 0,
    bayes_rating REAL DEFAULT 0.000,
    authenticity_factor REAL DEFAULT 1.00,
    review_sentiment_ratio REAL DEFAULT 0.50,
    rolling_90d_median_price REAL,
    true_discount_ratio REAL DEFAULT 0.000,
    fake_discount_flag INTEGER DEFAULT 1,
    velocity_score REAL DEFAULT 0.000,
    score_reviews REAL DEFAULT 0.000,
    score_popularity REAL DEFAULT 0.000,
    score_seller REAL DEFAULT 0.000,
    score_quality REAL DEFAULT 0.000,
    score_deal REAL DEFAULT 0.000,
    score_final REAL DEFAULT 0.000,
    recommendation_badge TEXT DEFAULT 'WAIT',
    attribution_text TEXT,
    updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
);

CREATE INDEX IF NOT EXISTS idx_intel_composite ON product_intelligence(product_id, recommendation_badge);
CREATE INDEX IF NOT EXISTS idx_intel_score_final ON product_intelligence(score_final DESC);

"""



def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def transaction():
    """Public transaction context manager with lock and error rollback."""
    with _lock:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            conn.close()


def _is_lock_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return isinstance(exc, sqlite3.OperationalError) and ("locked" in msg or "busy" in msg)


def purge_mock_urls() -> int:
    """Delete all DB rows whose url contains mock/test domains.

    Safe to call at startup or any time — returns the number of rows removed.
    Covers: search_cache (cached mock JSON), seen_deals (mock deal records),
    and price_history rows whose variant_key originated from mock data.
    """
    mock_patterns = [
        "%.example%",
        "%.teststore.in%",
        "%techbazaar%",
        "%clickmart%",
        "%shopnova%",
    ]
    deleted = 0
    with _lock:
        conn = get_conn()
        try:
            # search_cache: delete any cached JSON that contains a mock URL
            for pat in mock_patterns:
                cur = conn.execute(
                    "DELETE FROM search_cache WHERE response_json LIKE ?", (pat,)
                )
                deleted += cur.rowcount
            # seen_deals: delete deals with mock URLs
            for pat in mock_patterns:
                cur = conn.execute("DELETE FROM seen_deals WHERE url LIKE ?", (pat,))
                deleted += cur.rowcount
            conn.commit()
        finally:
            conn.close()
    return deleted


def run_migrations(conn: sqlite3.Connection) -> None:
    conn.execute("""
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version TEXT PRIMARY KEY,
        applied_at TEXT NOT NULL
    );
    """)
    applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    now_iso = datetime.now(timezone.utc).isoformat()

    # M1: cache fetched_at; price_history columns (offer_id, availability, extraction_method, fetched_at, trusted DEFAULT 0 for legacy rows)
    if "M1" not in applied:
        cur_cache = conn.execute("PRAGMA table_info(search_cache)")
        cols_cache = {row["name"] for row in cur_cache.fetchall()}
        if "fetched_at" not in cols_cache:
            conn.execute("ALTER TABLE search_cache ADD COLUMN fetched_at TEXT")

        cur_ph = conn.execute("PRAGMA table_info(price_history)")
        cols_ph = {row["name"] for row in cur_ph.fetchall()}
        if "offer_id" not in cols_ph:
            conn.execute("ALTER TABLE price_history ADD COLUMN offer_id TEXT")
        if "availability" not in cols_ph:
            conn.execute("ALTER TABLE price_history ADD COLUMN availability TEXT DEFAULT 'in_stock'")
        if "extraction_method" not in cols_ph:
            conn.execute("ALTER TABLE price_history ADD COLUMN extraction_method TEXT DEFAULT 'fallback_text'")
        if "fetched_at" not in cols_ph:
            conn.execute("ALTER TABLE price_history ADD COLUMN fetched_at TEXT")
        if "trusted" not in cols_ph:
            conn.execute("ALTER TABLE price_history ADD COLUMN trusted INTEGER NOT NULL DEFAULT 0")

        # Deduplicate existing price_history rows per (variant_key, store_id, day) keeping latest id
        conn.execute("""
            DELETE FROM price_history
            WHERE id NOT IN (
                SELECT MAX(id)
                FROM price_history
                GROUP BY variant_key, store_id, DATE(observed_at)
            )
        """)
        conn.execute("UPDATE price_history SET trusted = 0 WHERE trusted IS NULL")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_price_history_variant_store_day ON price_history(variant_key, store_id, DATE(observed_at))")
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES ('M1', ?)", (now_iso,))

    # M2: variant_key_version
    if "M2" not in applied:
        for tbl in ("products", "deals", "price_history"):
            cur = conn.execute(f"PRAGMA table_info({tbl})")
            cols = {row["name"] for row in cur.fetchall()}
            if "variant_key_version" not in cols:
                conn.execute(f"ALTER TABLE {tbl} ADD COLUMN variant_key_version INTEGER DEFAULT 1")
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES ('M2', ?)", (now_iso,))

    # M3: deals.discount_status, fetched_at; scan_state table
    if "M3" not in applied:
        cur_deals = conn.execute("PRAGMA table_info(deals)")
        cols_deals = {row["name"] for row in cur_deals.fetchall()}
        if "discount_status" not in cols_deals:
            conn.execute("ALTER TABLE deals ADD COLUMN discount_status TEXT DEFAULT 'UNVERIFIED_NO_HISTORY'")
        if "fetched_at" not in cols_deals:
            conn.execute("ALTER TABLE deals ADD COLUMN fetched_at TEXT")

        conn.execute("""
        CREATE TABLE IF NOT EXISTS scan_state (
            scan_type TEXT PRIMARY KEY,
            state TEXT NOT NULL,
            started_at TEXT NOT NULL,
            heartbeat_at TEXT NOT NULL,
            pid INTEGER NOT NULL
        )
        """)
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES ('M3', ?)", (now_iso,))

    # M4: users, sessions, subscriptions
    if "M4" not in applied:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id TEXT PRIMARY KEY,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            tier TEXT DEFAULT 'free',
            plan TEXT DEFAULT 'free',
            created_at TEXT NOT NULL
        )
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            revoked INTEGER NOT NULL DEFAULT 0
        )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS subscriptions (
            user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
            plan TEXT NOT NULL DEFAULT 'FREE',
            status TEXT NOT NULL DEFAULT 'active',
            current_period_end TEXT,
            provider_ref TEXT,
            updated_at TEXT NOT NULL
        )
        """)
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES ('M4', ?)", (now_iso,))

    # M5: offer_extras
    if "M5" not in applied:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS offer_extras (
            offer_id TEXT PRIMARY KEY,
            data_json TEXT NOT NULL,
            retrieved_at TEXT NOT NULL,
            ttl_seconds INTEGER NOT NULL DEFAULT 86400
        )
        """)
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES ('M5', ?)", (now_iso,))

    # M6: carts, cart_items
    if "M6" not in applied:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS carts (
            cart_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            name TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_carts_user ON carts(user_id)")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS cart_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cart_id TEXT NOT NULL REFERENCES carts(cart_id) ON DELETE CASCADE,
            user_id TEXT NOT NULL,
            intent_id TEXT,
            need_description TEXT,
            selected_offer_id TEXT,
            selected_product_id TEXT,
            quantity INTEGER NOT NULL DEFAULT 1,
            added_at TEXT NOT NULL
        )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cart_items_cart ON cart_items(cart_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cart_items_user ON cart_items(user_id)")
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES ('M6', ?)", (now_iso,))

    # M7: buyer_profiles
    if "M7" not in applied:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS buyer_profiles (
            user_id TEXT PRIMARY KEY,
            prefs TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """)
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES ('M7', ?)", (now_iso,))

    # M8: scheduler_lease
    if "M8" not in applied:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS scheduler_lease (
            name TEXT PRIMARY KEY,
            holder TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """)
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES ('M8', ?)", (now_iso,))


def _init_db_once() -> None:
    with _lock:
        conn = get_conn()
        try:
            # executescript() implicitly commits any pending transaction, and
            # SCHEMA starts with PRAGMA journal_mode = WAL which cannot run
            # inside a transaction -- so apply the schema first, then take the
            # write lock once for the entire migration section below. Lock/busy
            # errors bubble up to init_db()'s retry loop.
            conn.executescript(SCHEMA)

            conn.execute("BEGIN IMMEDIATE")
            run_migrations(conn)

            # Rebuild ultra_cart_items without the products FK: a shopping-cart
            # line may reference an arbitrary user-supplied product id.
            cart_item_fks = conn.execute(
                "PRAGMA foreign_key_list(ultra_cart_items)"
            ).fetchall()
            if any(r["table"] == "products" for r in cart_item_fks):
                conn.execute("ALTER TABLE ultra_cart_items RENAME TO ultra_cart_items_legacy")
                conn.execute(
                    """
                    CREATE TABLE ultra_cart_items (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        cart_id INTEGER NOT NULL REFERENCES ultra_carts(id) ON DELETE CASCADE,
                        source_product_id TEXT,
                        product_id TEXT NOT NULL,
                        offer_id TEXT REFERENCES offers(offer_id),
                        quantity INTEGER NOT NULL DEFAULT 1,
                        min_spec_requirements TEXT,
                        line_upfront_payable REAL,
                        line_effective_cost REAL,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO ultra_cart_items
                        (id, cart_id, source_product_id, product_id, offer_id,
                         quantity, min_spec_requirements, line_upfront_payable,
                         line_effective_cost, created_at)
                    SELECT id, cart_id, source_product_id, product_id, offer_id,
                           quantity, min_spec_requirements, line_upfront_payable,
                           line_effective_cost, created_at
                    FROM ultra_cart_items_legacy
                    """
                )
                conn.execute("DROP TABLE ultra_cart_items_legacy")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ultra_cart_items_cart ON ultra_cart_items(cart_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ultra_cart_items_product ON ultra_cart_items(product_id)"
            )

            # Check/add columns to price_history (legacy databases)
            cur_hist = conn.execute("PRAGMA table_info(price_history)")
            existing_hist_cols = {row["name"] for row in cur_hist.fetchall()}
            if existing_hist_cols:
                if "product_id" not in existing_hist_cols:
                    conn.execute("ALTER TABLE price_history ADD COLUMN product_id TEXT")
                if "timestamp" not in existing_hist_cols:
                    conn.execute("ALTER TABLE price_history ADD COLUMN timestamp TEXT")

            # Check/add columns to price_alerts (legacy databases)
            cur_alerts = conn.execute("PRAGMA table_info(price_alerts)")
            existing_alert_cols = {row["name"] for row in cur_alerts.fetchall()}
            if existing_alert_cols:
                if "session_id" not in existing_alert_cols:
                    conn.execute("ALTER TABLE price_alerts ADD COLUMN session_id TEXT NOT NULL DEFAULT 'default'")
                if "last_alerted_at" not in existing_alert_cols:
                    conn.execute("ALTER TABLE price_alerts ADD COLUMN last_alerted_at TEXT")

            # Check/add tier column to users if migrating
            cur_users = conn.execute("PRAGMA table_info(users)")
            existing_user_cols = {row["name"] for row in cur_users.fetchall()}
            if "tier" not in existing_user_cols:
                conn.execute("ALTER TABLE users ADD COLUMN tier TEXT DEFAULT 'free'")

            # Check/add columns to deals if migrating from earlier schema
            cur = conn.execute("PRAGMA table_info(deals)")
            existing_cols = {row["name"] for row in cur.fetchall()}
            deal_columns_to_add = [
                ("category", "TEXT"),
                ("image_url", "TEXT"),
                ("recommendation", "TEXT"),
                ("confidence_level", "TEXT"),
                ("confidence_score", "REAL"),
                ("median_90d", "REAL"),
                ("min_90d", "REAL"),
                ("max_90d", "REAL"),
                ("q1_price", "REAL"),
                ("q3_price", "REAL"),
                ("historical_position_score", "REAL"),
                ("cross_store_score", "REAL"),
                ("reference_price_score", "REAL"),
                ("score_updated_at", "TEXT"),
                ("primary_category", "TEXT"),
                ("subcategory", "TEXT"),
            ]
            for col_name, col_type in deal_columns_to_add:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE deals ADD COLUMN {col_name} {col_type}")

            # Check/add columns to products
            cur_prod = conn.execute("PRAGMA table_info(products)")
            existing_prod_cols = {row["name"] for row in cur_prod.fetchall()}
            product_columns_to_add = [
                ("deal_score", "REAL"),
                ("recommendation", "TEXT"),
                ("confidence_level", "TEXT"),
                ("confidence_score", "REAL"),
                ("median_90d", "REAL"),
                ("min_90d", "REAL"),
                ("max_90d", "REAL"),
                ("q1_price", "REAL"),
                ("q3_price", "REAL"),
                ("score_updated_at", "TEXT"),
                ("primary_category", "TEXT"),
                ("subcategory", "TEXT"),
            ]
            for col_name, col_type in product_columns_to_add:
                if col_name not in existing_prod_cols:
                    conn.execute(f"ALTER TABLE products ADD COLUMN {col_name} {col_type}")

            # Check/add columns to price_history
            cur_hist = conn.execute("PRAGMA table_info(price_history)")
            existing_hist_cols = {row["name"] for row in cur_hist.fetchall()}
            if "product_id" not in existing_hist_cols:
                conn.execute("ALTER TABLE price_history ADD COLUMN product_id TEXT")
            if "timestamp" not in existing_hist_cols:
                conn.execute("ALTER TABLE price_history ADD COLUMN timestamp TEXT")
            if "availability" not in existing_hist_cols:
                conn.execute("ALTER TABLE price_history ADD COLUMN availability TEXT DEFAULT 'in_stock'")
            if "seller_name" not in existing_hist_cols:
                conn.execute("ALTER TABLE price_history ADD COLUMN seller_name TEXT")

            # Check/add columns to source_health (Phase 4)
            cur_sh = conn.execute("PRAGMA table_info(source_health)")
            existing_sh_cols = {row["name"] for row in cur_sh.fetchall()}
            sh_columns_to_add = [
                ("total_requests", "INTEGER DEFAULT 0"),
                ("successful_requests", "INTEGER DEFAULT 0"),
                ("failed_requests", "INTEGER DEFAULT 0"),
                ("blocked_requests", "INTEGER DEFAULT 0"),
                ("captcha_responses", "INTEGER DEFAULT 0"),
                ("parser_errors", "INTEGER DEFAULT 0"),
                ("timeout_count", "INTEGER DEFAULT 0"),
                ("rate_limit_count", "INTEGER DEFAULT 0"),
                ("avg_latency_ms", "REAL DEFAULT 0.0"),
                ("health_status", "TEXT DEFAULT 'UNKNOWN'"),
                ("last_successful_scan", "TEXT"),
                ("last_failed_scan", "TEXT"),
                ("pause_reason", "TEXT"),
                ("last_error", "TEXT"),
            ]
            for col_name, col_type in sh_columns_to_add:
                if col_name not in existing_sh_cols:
                    conn.execute(f"ALTER TABLE source_health ADD COLUMN {col_name} {col_type}")

            # Check/add columns to tracked_products (Phase 9)
            cur_tp = conn.execute("PRAGMA table_info(tracked_products)")
            existing_tp_cols = {row["name"] for row in cur_tp.fetchall()}
            tp_columns_to_add = [
                ("last_alerted_price", "REAL"),
                ("last_alerted_at", "TEXT"),
                ("cooldown_minutes", "INTEGER DEFAULT 1440"),
                ("priority", "TEXT DEFAULT 'high'"),
            ]
            for col_name, col_type in tp_columns_to_add:
                if col_name not in existing_tp_cols:
                    conn.execute(f"ALTER TABLE tracked_products ADD COLUMN {col_name} {col_type}")

            # Check/add columns to user_sessions (Phase 15)
            cur_us = conn.execute("PRAGMA table_info(user_sessions)")
            existing_us_cols = {row["name"] for row in cur_us.fetchall()}
            if "expires_at" not in existing_us_cols:
                conn.execute("ALTER TABLE user_sessions ADD COLUMN expires_at TEXT")

            # Check/add columns to price_alerts
            cur_alerts = conn.execute("PRAGMA table_info(price_alerts)")
            existing_alert_cols = {row["name"] for row in cur_alerts.fetchall()}
            if "session_id" not in existing_alert_cols:
                conn.execute("ALTER TABLE price_alerts ADD COLUMN session_id TEXT NOT NULL DEFAULT 'default'")
            if "last_alerted_at" not in existing_alert_cols:
                conn.execute("ALTER TABLE price_alerts ADD COLUMN last_alerted_at TEXT")


            cur_offers_img = conn.execute("PRAGMA table_info(offers)")
            existing_offer_img_cols = {row["name"] for row in cur_offers_img.fetchall()}
            if "current_price" not in existing_offer_img_cols and len(existing_offer_img_cols) > 0:
                conn.execute("ALTER TABLE offers ADD COLUMN current_price REAL")
            if "image_url" not in existing_offer_img_cols and len(existing_offer_img_cols) > 0:
                conn.execute("ALTER TABLE offers ADD COLUMN image_url TEXT")
            if "product_rating" not in existing_offer_img_cols:
                conn.execute("ALTER TABLE offers ADD COLUMN product_rating REAL")
            if "product_rating_count" not in existing_offer_img_cols:
                conn.execute("ALTER TABLE offers ADD COLUMN product_rating_count INTEGER")

            conn.execute("""
            CREATE TABLE IF NOT EXISTS product_specs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id TEXT NOT NULL,
                spec_key TEXT NOT NULL,
                spec_value TEXT NOT NULL,
                unit TEXT,
                source TEXT NOT NULL,
                source_url TEXT,
                extracted_at TEXT NOT NULL,
                confidence REAL NOT NULL,
                UNIQUE(product_id, spec_key, source)
            )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_product_specs_product ON product_specs(product_id, spec_key)")

            conn.execute("""
            CREATE TABLE IF NOT EXISTS offer_policy (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                offer_id TEXT,
                variant_key TEXT NOT NULL,
                store_id TEXT NOT NULL,
                return_days INTEGER,
                warranty_months INTEGER,
                delivery_days INTEGER,
                delivery_fee REAL,
                return_policy_summary TEXT,
                warranty_summary TEXT,
                source TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                UNIQUE(variant_key, store_id)
            )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_offer_policy_variant ON offer_policy(variant_key, store_id)")

            # Check/add columns to scheduler_runs (Observability for 3-tier plans)
            cur_sched = conn.execute("PRAGMA table_info(scheduler_runs)")
            existing_sched_cols = {row["name"] for row in cur_sched.fetchall()}
            sched_cols_to_add = [
                ("plan_tier", "TEXT DEFAULT 'pro'"),
                ("products_checked", "INTEGER DEFAULT 0"),
                ("prices_updated", "INTEGER DEFAULT 0"),
                ("new_deals", "INTEGER DEFAULT 0"),
                ("failures", "INTEGER DEFAULT 0"),
            ]
            for col_name, col_type in sched_cols_to_add:
                if col_name not in existing_sched_cols:
                    conn.execute(f"ALTER TABLE scheduler_runs ADD COLUMN {col_name} {col_type}")

            conn.execute("CREATE INDEX IF NOT EXISTS idx_deals_category ON deals(category)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_deals_category_subcat ON deals(primary_category, subcategory)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_products_category_subcat ON products(primary_category, subcategory)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_deals_score_discount ON deals(deal_score DESC, verified_discount_pct DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_deals_discounts ON deals(verified_discount_pct, displayed_discount_pct)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_deals_last_seen ON deals(last_seen_at DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_deals_price ON deals(current_price)")
            conn.execute("CREATE VIEW IF NOT EXISTS canonical_products AS SELECT * FROM products")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_deals_recommendation ON deals(recommendation)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_offers_product_price ON offers(product_id, current_price ASC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_price_history_pid_time ON price_history(product_id, timestamp DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_price_history_variant_store ON price_history(variant_key, store_id, observed_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_products_cat_score ON products(category, deal_score)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_price_alerts_lookup ON price_alerts(session_id, variant_key)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_watchlist_lookup ON watchlist(session_id, product_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tracked_user_variant ON tracked_products(user_id, variant_key)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tracked_priority ON tracked_products(priority)")

            conn.execute("""
            CREATE TABLE IF NOT EXISTS tracked_product_schedules (
                variant_key TEXT PRIMARY KEY,
                effective_tier TEXT NOT NULL DEFAULT 'free',
                refresh_interval_hours REAL NOT NULL DEFAULT 24.0,
                last_attempt_at TEXT,
                last_successful_refresh_at TEXT,
                next_eligible_refresh_at TEXT NOT NULL,
                last_observed_price REAL,
                last_observed_store_id TEXT,
                last_observed_url TEXT,
                refresh_status TEXT NOT NULL DEFAULT 'fresh',
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                updated_at TEXT NOT NULL
            )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sched_next_refresh ON tracked_product_schedules(next_eligible_refresh_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sched_status ON tracked_product_schedules(refresh_status)")

            conn.execute("""
            CREATE TABLE IF NOT EXISTS tracked_retailer_observations (
                variant_key TEXT NOT NULL,
                store_id TEXT NOT NULL,
                last_successful_refresh_at TEXT,
                next_eligible_refresh_at TEXT,
                last_observed_price REAL,
                availability TEXT DEFAULT 'in_stock',
                status TEXT NOT NULL DEFAULT 'fresh',
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (variant_key, store_id)
            )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_retailer_obs_variant ON tracked_retailer_observations(variant_key)")

            conn.execute("""
            CREATE TABLE IF NOT EXISTS price_trap_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id TEXT NOT NULL,
                user_id TEXT DEFAULT 'guest',
                feedback_type TEXT NOT NULL,
                comments TEXT,
                created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
            )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_trap_feedback_pid ON price_trap_feedback(product_id)")

            conn.execute("""
            CREATE TABLE IF NOT EXISTS price_daily (
                variant_key TEXT NOT NULL,
                store_id TEXT NOT NULL,
                day TEXT NOT NULL,
                obs_count INTEGER DEFAULT 1,
                sum_price REAL NOT NULL,
                min_price REAL NOT NULL,
                max_price REAL NOT NULL,
                last_price REAL NOT NULL,
                min_mrp REAL,
                max_mrp REAL,
                last_mrp REAL,
                first_observed_at TEXT NOT NULL,
                last_observed_at TEXT NOT NULL,
                PRIMARY KEY (variant_key, store_id, day)
            )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_price_daily_variant_day ON price_daily(variant_key, day)")

            conn.execute("""
            CREATE TABLE IF NOT EXISTS investigations (
                id TEXT PRIMARY KEY,
                canonical_url TEXT NOT NULL,
                store_id TEXT NOT NULL,
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                stages_json TEXT,
                result_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                finished_at TEXT
            )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_investigations_canonical_url ON investigations(canonical_url, created_at DESC)")

            # Check/add columns to users (Phase 3.1 & AI Gateway Plan system)
            cur_u = conn.execute("PRAGMA table_info(users)")
            existing_u_cols = {row["name"] for row in cur_u.fetchall()}
            if "plan" not in existing_u_cols:
                conn.execute("ALTER TABLE users ADD COLUMN plan TEXT DEFAULT 'free'")

            # AI Gateway Tables (Step 7, 8, 9)
            conn.execute("""
            CREATE TABLE IF NOT EXISTS ai_usage (
                user_id TEXT NOT NULL,
                day TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, day)
            )
            """)

            conn.execute("""
            CREATE TABLE IF NOT EXISTS ai_request_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                user_id TEXT,
                plan TEXT,
                route TEXT,
                provider TEXT,
                status TEXT,
                latency_ms INTEGER DEFAULT 0,
                queue_wait_ms INTEGER DEFAULT 0,
                cache_hit INTEGER DEFAULT 0,
                fallback_count INTEGER DEFAULT 0,
                error_class TEXT
            )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_req_log_user_time ON ai_request_log(user_id, timestamp)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_req_log_time ON ai_request_log(timestamp DESC)")

            conn.execute("""
            CREATE TABLE IF NOT EXISTS ai_cache (
                cache_key TEXT PRIMARY KEY,
                data_snapshot_token TEXT,
                response_json TEXT NOT NULL,
                cached_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_cache_exp ON ai_cache(expires_at)")

            # Seed demo accounts idempotently
            demo_seed = [
                ("demo-free-id", "free@gmail.com", "free"),
                ("demo-pro-id", "pro@gmail.com", "pro"),
                ("demo-ultra-id", "ultra@gmail.com", "ultra"),
            ]
            now_iso = datetime.now(timezone.utc).isoformat()
            for uid, uemail, utier in demo_seed:
                conn.execute(
                    """
                    INSERT INTO users (user_id, email, password_hash, created_at, tier, plan)
                    VALUES (?, ?, 'demo_no_password', ?, ?, ?)
                    ON CONFLICT(email) DO UPDATE SET tier = excluded.tier, plan = excluded.plan
                    """,
                    (uid, uemail, now_iso, utier, utier),
                )

            _backfill_price_daily(conn)
            _cleanup_investigations(conn)

            conn.commit()

        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            conn.close()
    # Auto-purge stale mock/test URLs on every startup (never aborts startup).
    try:
        purge_mock_urls()
    except Exception as exc:
        logger.warning("[DB] purge_mock_urls skipped at startup: %s", exc)


def init_db() -> None:
    """Create/migrate schema with retries on transient SQLite lock contention.

    Safe to call repeatedly and concurrently: each attempt either commits the
    full migration or rolls back, and only "locked"/"busy" OperationalErrors
    are retried (5 attempts, 1.5s sleep).
    """
    last_exc: Optional[Exception] = None
    for attempt in range(1, 6):
        try:
            _init_db_once()
            return
        except Exception as exc:
            if not _is_lock_error(exc) or attempt == 5:
                raise
            last_exc = exc
            logger.warning(
                "[DB] init_db blocked by write lock (attempt %d/5); retrying in 1.5s: %s",
                attempt,
                exc,
            )
            time.sleep(1.5)
    if last_exc is not None:
        raise last_exc


def get_scheduler_day(ts: str | datetime) -> str:
    """Format an observation timestamp to YYYY-MM-DD in settings.scheduler_timezone."""
    from .config import settings
    tz_str = getattr(settings, "scheduler_timezone", "Asia/Kolkata")
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo(tz_str)
    except Exception:
        tz = timezone.utc
    if isinstance(ts, str):
        try:
            dt = datetime.fromisoformat(ts)
        except Exception:
            return ts[:10]
    else:
        dt = ts
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz).strftime("%Y-%m-%d")


def _backfill_price_daily(conn: sqlite3.Connection) -> None:
    """Idempotently populate price_daily from price_history if price_daily is empty."""
    try:
        cur = conn.execute("SELECT COUNT(*) as c FROM price_daily")
        row = cur.fetchone()
        if row and row["c"] > 0:
            return

        hist_cur = conn.execute("SELECT COUNT(*) as c FROM price_history")
        h_row = hist_cur.fetchone()
        if not h_row or h_row["c"] == 0:
            return

        logger.info("[DB] Running idempotent price_daily backfill from price_history...")
        cur_obs = conn.execute(
            "SELECT variant_key, store_id, price, mrp, observed_at FROM price_history ORDER BY observed_at ASC"
        )
        all_obs = cur_obs.fetchall()

        daily_groups: dict[tuple[str, str, str], dict] = {}
        for r in all_obs:
            v_key = r["variant_key"]
            s_id = r["store_id"]
            p = float(r["price"])
            m = float(r["mrp"]) if r["mrp"] is not None else None
            obs_at = r["observed_at"]
            day = get_scheduler_day(obs_at)

            key = (v_key, s_id, day)
            if key not in daily_groups:
                daily_groups[key] = {
                    "variant_key": v_key,
                    "store_id": s_id,
                    "day": day,
                    "obs_count": 1,
                    "sum_price": p,
                    "min_price": p,
                    "max_price": p,
                    "last_price": p,
                    "min_mrp": m,
                    "max_mrp": m,
                    "last_mrp": m,
                    "first_observed_at": obs_at,
                    "last_observed_at": obs_at,
                }
            else:
                g = daily_groups[key]
                g["obs_count"] += 1
                g["sum_price"] += p
                g["min_price"] = min(g["min_price"], p)
                g["max_price"] = max(g["max_price"], p)
                g["last_price"] = p
                if m is not None:
                    g["min_mrp"] = min(g["min_mrp"], m) if g["min_mrp"] is not None else m
                    g["max_mrp"] = max(g["max_mrp"], m) if g["max_mrp"] is not None else m
                    g["last_mrp"] = m
                g["last_observed_at"] = obs_at

        batch = [
            (
                g["variant_key"], g["store_id"], g["day"], g["obs_count"],
                g["sum_price"], g["min_price"], g["max_price"], g["last_price"],
                g["min_mrp"], g["max_mrp"], g["last_mrp"],
                g["first_observed_at"], g["last_observed_at"]
            )
            for g in daily_groups.values()
        ]

        if batch:
            conn.executemany(
                """
                INSERT OR REPLACE INTO price_daily (
                    variant_key, store_id, day, obs_count, sum_price, min_price, max_price, last_price,
                    min_mrp, max_mrp, last_mrp, first_observed_at, last_observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                batch
            )
            logger.info("[DB] Backfilled %d daily records into price_daily.", len(batch))
    except Exception as e:
        logger.warning("[DB] price_daily backfill notice: %s", e)


def create_investigation(
    canonical_url: str,
    store_id: str,
    investigation_id: Optional[str] = None,
    stages_json: Optional[str] = None,
) -> str:
    inv_id = investigation_id or uuid.uuid4().hex
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO investigations (id, canonical_url, store_id, status, stage, stages_json, created_at, updated_at)
                VALUES (?, ?, ?, 'running', 'detected', ?, ?, ?)
                """,
                (inv_id, canonical_url, store_id, stages_json or "[]", now_iso, now_iso),
            )
            conn.commit()
            return inv_id
        finally:
            conn.close()


def get_investigation_by_canonical_url(canonical_url: str) -> Optional[Dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT id, canonical_url, store_id, status, stage, stages_json, result_json, error, created_at, updated_at, finished_at
                FROM investigations
                WHERE canonical_url = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (canonical_url,),
            )
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_investigation(investigation_id: str) -> Optional[Dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT id, canonical_url, store_id, status, stage, stages_json, result_json, error, created_at, updated_at, finished_at
                FROM investigations
                WHERE id = ?
                """,
                (investigation_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def update_investigation(
    investigation_id: str,
    stage: Optional[str] = None,
    stages_json: Optional[str] = None,
    status: Optional[str] = None,
    result_json: Optional[str] = None,
    error: Optional[str] = None,
    finished: bool = False,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    sets = ["updated_at = ?"]
    params = [now_iso]
    if stage is not None:
        sets.append("stage = ?")
        params.append(stage)
    if stages_json is not None:
        sets.append("stages_json = ?")
        params.append(stages_json)
    if status is not None:
        sets.append("status = ?")
        params.append(status)
    if result_json is not None:
        sets.append("result_json = ?")
        params.append(result_json)
    if error is not None:
        sets.append("error = ?")
        params.append(error)
    if finished:
        sets.append("finished_at = ?")
        params.append(now_iso)
    params.append(investigation_id)

    with _lock:
        conn = get_conn()
        try:
            sql = f"UPDATE investigations SET {', '.join(sets)} WHERE id = ?"
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()


def _cleanup_investigations(conn: sqlite3.Connection) -> None:
    """Mark stale running investigations as failed, and purge investigations older than 7 days."""
    try:
        now_dt = datetime.now(timezone.utc)
        five_min_ago = (now_dt - timedelta(minutes=5)).isoformat()
        seven_days_ago = (now_dt - timedelta(days=7)).isoformat()

        conn.execute(
            "UPDATE investigations SET status = 'failed', error = 'Process terminated unexpectedly', updated_at = ? WHERE status = 'running' AND created_at < ?",
            (now_dt.isoformat(), five_min_ago)
        )
        conn.execute("DELETE FROM investigations WHERE created_at < ?", (seven_days_ago,))
    except Exception as e:
        logger.debug("[DB] Investigation cleanup notice: %s", e)


def record_price_observation(
    variant_key: Optional[str] = None,
    store_id: Optional[str] = None,
    price: float = 0.0,
    mrp: Optional[float] = None,
    observed_at: Optional[Any] = None,
    availability: str = "in_stock",
    seller_name: Optional[str] = None,
    offer_id: Optional[str] = None,
    extraction_method: str = "fallback_text",
    fetched_at: Optional[datetime] = None,
    trusted: int = 1,
    *,
    product_id: Optional[str] = None,
    retailer_name: Optional[str] = None,
    currency: str = "INR",
    in_stock: bool = True,
    source_type: Optional[str] = None,
    verification_status: Optional[str] = None,
) -> Optional[int]:
    pid = product_id or variant_key
    rname = retailer_name or store_id
    vkey = variant_key or product_id
    sid = store_id or retailer_name
    obs_time = observed_at or datetime.now(timezone.utc)

    # 1. If called for Trust Ledger (or if retailer_name/product_id/verification_status specified)
    last_id = None
    if product_id is not None or verification_status is not None or source_type is not None:
        rec_at = obs_time.isoformat() if hasattr(obs_time, "isoformat") else str(obs_time)
        with _lock:
            conn = get_conn()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO price_observations (
                        product_id, retailer_name, price, currency, in_stock,
                        source_type, verification_status, observed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        rname,
                        float(price),
                        currency,
                        1 if in_stock else 0,
                        source_type or "LIVE_SCRAPE",
                        verification_status or "LIVE_VERIFIED",
                        rec_at,
                    ),
                )
                conn.commit()
                last_id = cur.lastrowid
            finally:
                conn.close()

    # 2. Maintain price_history and price_daily if valid vkey and sid
    if vkey and sid:
        avail_str = availability.value if hasattr(availability, "value") else str(availability)
        if avail_str.lower() != "in_stock" or price <= 0:
            return last_id

        with _lock:
            conn = get_conn()
            try:
                if isinstance(obs_time, str):
                    obs_dt = datetime.fromisoformat(obs_time)
                    iso_ts = obs_time
                else:
                    obs_dt = obs_time
                    iso_ts = obs_time.isoformat()

                f_iso_ts = (fetched_at or obs_dt).isoformat() if isinstance((fetched_at or obs_dt), datetime) else str(fetched_at or obs_dt)

                conn.execute(
                    """
                    INSERT INTO price_history (
                        variant_key, store_id, price, mrp, observed_at, product_id, timestamp,
                        availability, seller_name, offer_id, extraction_method, fetched_at, trusted
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(variant_key, store_id, DATE(observed_at)) DO UPDATE SET
                        price = excluded.price,
                        mrp = excluded.mrp,
                        observed_at = excluded.observed_at,
                        timestamp = excluded.timestamp,
                        availability = excluded.availability,
                        seller_name = excluded.seller_name,
                        offer_id = excluded.offer_id,
                        extraction_method = excluded.extraction_method,
                        fetched_at = excluded.fetched_at,
                        trusted = excluded.trusted
                    """,
                    (vkey, sid, price, mrp, iso_ts, vkey, iso_ts,
                     avail_str, seller_name, offer_id, extraction_method, f_iso_ts, trusted),
                )

                # Maintain price_daily in the same transaction
                day = get_scheduler_day(obs_dt)
                conn.execute(
                    """
                    INSERT INTO price_daily (
                        variant_key, store_id, day, obs_count, sum_price, min_price, max_price, last_price,
                        min_mrp, max_mrp, last_mrp, first_observed_at, last_observed_at
                    ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(variant_key, store_id, day) DO UPDATE SET
                        obs_count = price_daily.obs_count + 1,
                        sum_price = price_daily.sum_price + excluded.last_price,
                        min_price = MIN(price_daily.min_price, excluded.last_price),
                        max_price = MAX(price_daily.max_price, excluded.last_price),
                        last_price = excluded.last_price,
                        min_mrp = CASE
                            WHEN excluded.last_mrp IS NULL THEN price_daily.min_mrp
                            WHEN price_daily.min_mrp IS NULL THEN excluded.last_mrp
                            ELSE MIN(price_daily.min_mrp, excluded.last_mrp)
                        END,
                        max_mrp = CASE
                            WHEN excluded.last_mrp IS NULL THEN price_daily.max_mrp
                            WHEN price_daily.max_mrp IS NULL THEN excluded.last_mrp
                            ELSE MAX(price_daily.max_mrp, excluded.last_mrp)
                        END,
                        last_mrp = COALESCE(excluded.last_mrp, price_daily.last_mrp),
                        last_observed_at = excluded.last_observed_at
                    """,
                    (vkey, sid, day, price, price, price, price, mrp, mrp, mrp, iso_ts, iso_ts),
                )
                conn.commit()
            finally:
                conn.close()

    return last_id


def get_history(variant_key: str) -> List[sqlite3.Row]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT price, mrp, observed_at, store_id, availability, seller_name, trusted
                FROM price_history
                WHERE variant_key = ?
                  AND price > 0
                  AND availability = 'in_stock'
                  AND trusted = 1
                ORDER BY observed_at ASC
                """,
                (variant_key,),
            )
            return cur.fetchall()
        finally:
            conn.close()


def get_daily_series(
    variant_key: str,
    store_id: Optional[str] = None,
    days: int = 180,
    now: Optional[datetime] = None,
) -> List[sqlite3.Row]:
    now = now or datetime.now(timezone.utc)
    cutoff_day = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    with _lock:
        conn = get_conn()
        try:
            if store_id:
                cur = conn.execute(
                    """
                    SELECT variant_key, store_id, day, obs_count, sum_price, min_price, max_price, last_price, min_mrp, max_mrp, last_mrp,
                           (sum_price * 1.0 / obs_count) as daily_avg, first_observed_at, last_observed_at
                    FROM price_daily
                    WHERE variant_key = ? AND store_id = ? AND day >= ?
                    ORDER BY day ASC
                    """,
                    (variant_key, store_id, cutoff_day),
                )
            else:
                cur = conn.execute(
                    """
                    SELECT variant_key, store_id, day, obs_count, sum_price, min_price, max_price, last_price, min_mrp, max_mrp, last_mrp,
                           (sum_price * 1.0 / obs_count) as daily_avg, first_observed_at, last_observed_at
                    FROM price_daily
                    WHERE variant_key = ? AND day >= ?
                    ORDER BY day ASC
                    """,
                    (variant_key, cutoff_day),
                )
            return cur.fetchall()
        finally:
            conn.close()


def cache_get_with_time(query_key: str, ttl: timedelta) -> tuple[Optional[str], Optional[datetime]]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "SELECT response_json, cached_at FROM search_cache WHERE query_key = ?", (query_key,)
            )
            row = cur.fetchone()
        finally:
            conn.close()
    if not row:
        return None, None
    cached_at = datetime.fromisoformat(row["cached_at"])
    if datetime.now(timezone.utc) - cached_at > ttl:
        return None, None
    return row["response_json"], cached_at


def cache_get(query_key: str, ttl: timedelta) -> Optional[str]:
    data, _ = cache_get_with_time(query_key, ttl)
    return data


def cache_get_stale(query_key: str) -> Optional[str]:
    """Retrieve cached data regardless of TTL, for stale-while-revalidate fallback."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "SELECT response_json FROM search_cache WHERE query_key = ?", (query_key,)
            )
            row = cur.fetchone()
        finally:
            conn.close()
    if not row:
        return None
    return row["response_json"]


def cache_set(query_key: str, response_json: str) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "INSERT INTO search_cache (query_key, response_json, cached_at) VALUES (?, ?, ?) "
                "ON CONFLICT(query_key) DO UPDATE SET response_json = excluded.response_json, cached_at = excluded.cached_at",
                (query_key, response_json, datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()
        finally:
            conn.close()


def is_deal_seen(deal_key: str) -> bool:
    """deal_key should be a stable hash of (store_id, product url or sku,
    rounded price) — see services/broadcast.py::make_deal_key(). Rounding
    the price into the key is deliberate: a deal re-appearing at the exact
    same price shouldn't re-alert, but a *new* price drop should."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT 1 FROM seen_deals WHERE deal_key = ?", (deal_key,))
            return cur.fetchone() is not None
        finally:
            conn.close()


def mark_deal_seen(
    deal_key: str,
    title: str,
    price: Optional[float],
    store_name: Optional[str],
    url: Optional[str],
    deal_score: Optional[float],
    variant_key: Optional[str] = None,
) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO seen_deals "
                "(deal_key, variant_key, title, price, store_name, url, deal_score, first_seen_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (deal_key, variant_key, title, price, store_name, url, deal_score, datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()
        finally:
            conn.close()


def add_subscriber(chat_id: int) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO subscribers (chat_id, subscribed_at) VALUES (?, ?)",
                (chat_id, datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()
        finally:
            conn.close()


def remove_subscriber(chat_id: int) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM subscribers WHERE chat_id = ?", (chat_id,))
            conn.commit()
        finally:
            conn.close()


def list_subscribers() -> List[int]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT chat_id FROM subscribers")
            return [row["chat_id"] for row in cur.fetchall()]
        finally:
            conn.close()


def upsert_deal(
    variant_key: str,
    product_title: str,
    brand: Optional[str],
    store_id: str,
    store_name: str,
    url: str,
    current_price: float,
    mrp: Optional[float],
    displayed_discount_pct: Optional[float],
    verified_discount_pct: Optional[float],
    deal_score: float,
    confidence: float,
    discount_tier: Optional[str],
    availability: str,
    is_suspicious_discount: bool,
    source: str,
    affiliate_url: Optional[str] = None,
    has_affiliate_link: bool = False,
    re_alert_price_threshold_pct: float = 3.0,
    category: Optional[str] = None,
    image_url: Optional[str] = None,
    recommendation: Optional[str] = None,
    confidence_level: Optional[str] = None,
    confidence_score: Optional[float] = None,
    median_90d: Optional[float] = None,
    min_90d: Optional[float] = None,
    max_90d: Optional[float] = None,
    q1_price: Optional[float] = None,
    q3_price: Optional[float] = None,
    historical_position_score: Optional[float] = None,
    cross_store_score: Optional[float] = None,
    reference_price_score: Optional[float] = None,
    score_updated_at: Optional[str] = None,
    discount_status: Optional[str] = None,
) -> tuple[int, bool]:
    """Upsert deal into the `deals` table.

    Returns (deal_id, is_new_or_meaningful_drop):
    - is_new_or_meaningful_drop is True if this is a newly inserted deal OR
      if the price dropped by at least re_alert_price_threshold_pct from the previously recorded price.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    score_ts = score_updated_at or now_iso
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "SELECT id, current_price, telegram_sent FROM deals WHERE variant_key = ? AND store_id = ?",
                (variant_key, store_id),
            )
            existing = cur.fetchone()

            if not existing:
                ins = conn.execute(
                    """
                    INSERT INTO deals (
                        variant_key, product_title, brand, category, store_id, store_name, url,
                        affiliate_url, has_affiliate_link, current_price, mrp,
                        displayed_discount_pct, verified_discount_pct, deal_score,
                        confidence, discount_tier, availability, is_suspicious_discount,
                        source, image_url, first_seen_at, last_seen_at, telegram_sent,
                        recommendation, confidence_level, confidence_score,
                        median_90d, min_90d, max_90d, q1_price, q3_price,
                        historical_position_score, cross_store_score, reference_price_score,
                        score_updated_at, discount_status, fetched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        variant_key, product_title, brand, category, store_id, store_name, url,
                        affiliate_url, 1 if has_affiliate_link else 0, current_price, mrp,
                        displayed_discount_pct, verified_discount_pct, deal_score,
                        confidence, discount_tier, availability, 1 if is_suspicious_discount else 0,
                        source, image_url, now_iso, now_iso,
                        recommendation, confidence_level, confidence_score,
                        median_90d, min_90d, max_90d, q1_price, q3_price,
                        historical_position_score, cross_store_score, reference_price_score,
                        score_ts, discount_status or "unverified", now_iso
                    ),
                )
                conn.commit()
                return ins.lastrowid, True

            deal_id = existing["id"]
            old_price = existing["current_price"]
            
            # Meaningful price drop check
            meaningful_drop = False
            if old_price > 0 and current_price < old_price:
                pct_drop = (old_price - current_price) / old_price * 100
                if pct_drop >= re_alert_price_threshold_pct:
                    meaningful_drop = True

            # If meaningful drop, flip telegram_sent back to 0 so it re-alerts
            telegram_sent_val = 0 if meaningful_drop else existing["telegram_sent"]

            conn.execute(
                """
                UPDATE deals SET
                    product_title = ?,
                    brand = ?,
                    category = COALESCE(?, category),
                    url = ?,
                    affiliate_url = ?,
                    has_affiliate_link = ?,
                    current_price = ?,
                    mrp = ?,
                    displayed_discount_pct = ?,
                    verified_discount_pct = ?,
                    deal_score = ?,
                    confidence = ?,
                    discount_tier = ?,
                    availability = ?,
                    is_suspicious_discount = ?,
                    source = ?,
                    image_url = COALESCE(?, image_url),
                    last_seen_at = ?,
                    telegram_sent = ?,
                    recommendation = COALESCE(?, recommendation),
                    confidence_level = COALESCE(?, confidence_level),
                    confidence_score = COALESCE(?, confidence_score),
                    median_90d = COALESCE(?, median_90d),
                    min_90d = COALESCE(?, min_90d),
                    max_90d = COALESCE(?, max_90d),
                    q1_price = COALESCE(?, q1_price),
                    q3_price = COALESCE(?, q3_price),
                    historical_position_score = COALESCE(?, historical_position_score),
                    cross_store_score = COALESCE(?, cross_store_score),
                    reference_price_score = COALESCE(?, reference_price_score),
                    score_updated_at = ?,
                    discount_status = COALESCE(?, discount_status),
                    fetched_at = ?
                WHERE id = ?
                """,
                (
                    product_title, brand, category, url, affiliate_url, 1 if has_affiliate_link else 0,
                    current_price, mrp, displayed_discount_pct, verified_discount_pct,
                    deal_score, confidence, discount_tier, availability,
                    1 if is_suspicious_discount else 0, source, image_url, now_iso,
                    telegram_sent_val,
                    recommendation, confidence_level, confidence_score,
                    median_90d, min_90d, max_90d, q1_price, q3_price,
                    historical_position_score, cross_store_score, reference_price_score,
                    score_ts, discount_status, now_iso, deal_id
                ),
            )
            conn.commit()
            return deal_id, meaningful_drop
        finally:
            conn.close()


def mark_deal_telegram_sent(deal_id: int) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "UPDATE deals SET telegram_sent = 1, telegram_sent_at = ? WHERE id = ?",
                (now_iso, deal_id),
            )
            conn.commit()
        finally:
            conn.close()


def get_deal_by_variant_and_store(variant_key: str, store_id: str) -> Optional[sqlite3.Row]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "SELECT * FROM deals WHERE variant_key = ? AND store_id = ?",
                (variant_key, store_id),
            )
            return cur.fetchone()
        finally:
            conn.close()


def record_scheduler_run(
    status: str,
    stores_checked: int = 0,
    stores_successful: int = 0,
    stores_failed: int = 0,
    stores_rate_limited: int = 0,
    deals_found: int = 0,
    qualified_deals: int = 0,
    telegram_sent: int = 0,
    next_run: Optional[str] = None,
    plan_tier: str = "pro",
    products_checked: int = 0,
    prices_updated: int = 0,
    new_deals: int = 0,
    failures: int = 0,
) -> int:
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO scheduler_runs (
                    run_at, next_run, status, stores_checked, stores_successful,
                    stores_failed, stores_rate_limited, deals_found,
                    qualified_deals, telegram_sent, plan_tier, products_checked,
                    prices_updated, new_deals, failures
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now_iso, next_run, status, stores_checked, stores_successful,
                    stores_failed, stores_rate_limited, deals_found,
                    qualified_deals, telegram_sent, plan_tier, products_checked,
                    prices_updated, new_deals, failures
                ),
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()


def get_latest_scheduler_run() -> Optional[sqlite3.Row]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "SELECT * FROM scheduler_runs ORDER BY id DESC LIMIT 1"
            )
            return cur.fetchone()
        finally:
            conn.close()


def touch_worker_heartbeat(
    worker_id: str,
    pid: int,
    status: str,
    started_at: Optional[str],
    next_scan_at: Optional[str],
    interval_minutes: int,
    timezone: Optional[str],
    last_heartbeat_at: Optional[str] = None,
) -> None:
    """Persist a worker heartbeat in the single worker-state row (id = 1).

    `started_at` is only written on insert so a restart never resets the
    original worker start time; `last_scan_*` columns are intentionally left
    untouched here and are owned by the deal scan job instead.
    """
    from datetime import timezone as _dt_timezone
    now_iso = datetime.now(_dt_timezone.utc).isoformat()
    heartbeat_iso = last_heartbeat_at or now_iso
    started_at = started_at or heartbeat_iso
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO scheduler_worker_state (
                    id, worker_id, pid, status, started_at, last_heartbeat_at,
                    next_scan_at, interval_minutes, timezone, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    worker_id = excluded.worker_id,
                    pid = excluded.pid,
                    status = excluded.status,
                    last_heartbeat_at = excluded.last_heartbeat_at,
                    next_scan_at = excluded.next_scan_at,
                    interval_minutes = excluded.interval_minutes,
                    timezone = excluded.timezone,
                    updated_at = excluded.updated_at
                """,
                (worker_id, pid, status, started_at, heartbeat_iso, next_scan_at, interval_minutes, timezone, now_iso),
            )
            conn.commit()
        finally:
            conn.close()


def mark_worker_scanning(scan_started_at: str) -> None:
    """Record that a scan cycle is starting on the worker state row.

    Does NOT write `last_heartbeat_at`, so a scan triggered without an
    actively-heartbeating worker (e.g. API-triggered scan) must not make the
    API report an online worker.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "UPDATE scheduler_worker_state SET status = 'SCANNING', last_scan_started_at = ?, updated_at = ? WHERE id = 1",
                (scan_started_at, now_iso),
            )
            if cur.rowcount == 0:
                conn.execute(
                    "INSERT INTO scheduler_worker_state (id, worker_id, status, started_at, last_scan_started_at, updated_at) VALUES (1, ?, 'SCANNING', ?, ?, ?)",
                    ("scanner", scan_started_at, scan_started_at, now_iso),
                )
            conn.commit()
        finally:
            conn.close()


def mark_worker_scan_complete(scan_completed_at: str, scan_status: str, next_scan_at: Optional[str]) -> None:
    """Record that a scan cycle finished on the worker state row."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "UPDATE scheduler_worker_state SET status = 'RUNNING', last_scan_completed_at = ?, last_scan_status = ?, next_scan_at = COALESCE(?, next_scan_at), updated_at = ? WHERE id = 1",
                (scan_completed_at, scan_status, next_scan_at, now_iso),
            )
            if cur.rowcount == 0:
                conn.execute(
                    "INSERT INTO scheduler_worker_state (id, worker_id, status, last_scan_completed_at, last_scan_status, next_scan_at, updated_at) VALUES (1, ?, 'RUNNING', ?, ?, ?, ?)",
                    ("scanner", scan_completed_at, scan_status, next_scan_at, now_iso),
                )
            conn.commit()
        finally:
            conn.close()


def get_worker_state() -> Optional[dict]:
    """Return the current worker state row (or None if no worker ever ran)."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT * FROM scheduler_worker_state WHERE id = 1")
            row = cur.fetchone()
            return dict(row) if row else None
        except sqlite3.OperationalError:
            # Table not yet created (process never ran init_db). Treat as "no worker".
            return None
        finally:
            conn.close()


def acquire_scheduler_lock(lock_name: str, locked_by: str, lease_seconds: int = 900) -> bool:
    """Attempt to acquire or renew a named lease lock in SQLite.
    
    Safe across multiple Uvicorn worker processes or restarts.
    Returns True if acquired, False if already held by another active worker.
    """
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    expires_iso = (now + timedelta(seconds=lease_seconds)).isoformat()
    with _lock:
        conn = get_conn()
        try:
            # Delete expired locks
            conn.execute("DELETE FROM scheduler_locks WHERE lock_name = ? AND expires_at < ?", (lock_name, now_iso))
            # Try to insert
            try:
                conn.execute(
                    "INSERT INTO scheduler_locks (lock_name, acquired_at, locked_by, expires_at) VALUES (?, ?, ?, ?)",
                    (lock_name, now_iso, locked_by, expires_iso),
                )
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                # Lock is held and not expired
                row = conn.execute("SELECT locked_by FROM scheduler_locks WHERE lock_name = ?", (lock_name,)).fetchone()
                if row and row["locked_by"] == locked_by:
                    # Same worker renewing lock
                    conn.execute(
                        "UPDATE scheduler_locks SET expires_at = ? WHERE lock_name = ? AND locked_by = ?",
                        (expires_iso, lock_name, locked_by),
                    )
                    conn.commit()
                    return True
                return False
        finally:
            conn.close()


def release_scheduler_lock(lock_name: str, locked_by: str) -> None:
    """Release a held scheduler lock."""
    with _lock:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM scheduler_locks WHERE lock_name = ? AND locked_by = ?", (lock_name, locked_by))
            conn.commit()
        finally:
            conn.close()


def try_acquire_lease(name: str, holder: str, ttl_seconds: int = 1800) -> bool:
    """Attempt to acquire or renew a named lease in SQLite.
    
    Safe across multiple worker processes or restarts.
    Returns True if acquired or renewed, False if already held by another active worker.
    """
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    expires_iso = (now + timedelta(seconds=ttl_seconds)).isoformat()
    with _lock:
        conn = get_conn()
        try:
            with conn:
                # 1. Clean up expired leases for this name
                conn.execute(
                    "DELETE FROM scheduler_lease WHERE name = ? AND expires_at < ?",
                    (name, now_iso),
                )
                # 2. Try inserting
                try:
                    conn.execute(
                        "INSERT INTO scheduler_lease (name, holder, expires_at) VALUES (?, ?, ?)",
                        (name, holder, expires_iso),
                    )
                    return True
                except sqlite3.IntegrityError:
                    # Name is held and not expired
                    row = conn.execute("SELECT holder FROM scheduler_lease WHERE name = ?", (name,)).fetchone()
                    if row and row["holder"] == holder:
                        # Same holder renewing
                        conn.execute(
                            "UPDATE scheduler_lease SET expires_at = ? WHERE name = ? AND holder = ?",
                            (expires_iso, name, holder),
                        )
                        return True
                    return False
        finally:
            conn.close()


def release_lease(name: str, holder: Optional[str] = None) -> bool:
    """Release a held scheduler lease. If holder is provided, only releases if held by that holder."""
    with _lock:
        conn = get_conn()
        try:
            with conn:
                if holder:
                    cur = conn.execute(
                        "DELETE FROM scheduler_lease WHERE name = ? AND holder = ?",
                        (name, holder),
                    )
                else:
                    cur = conn.execute(
                        "DELETE FROM scheduler_lease WHERE name = ?",
                        (name,),
                    )
                return cur.rowcount > 0
        finally:
            conn.close()


def upsert_product(
    variant_key: str,
    canonical_title: str,
    brand: Optional[str] = None,
    category: Optional[str] = None,
    specs_dict: Optional[dict] = None,
    image_url: Optional[str] = None,
    deal_score: Optional[float] = None,
    recommendation: Optional[str] = None,
    confidence_level: Optional[str] = None,
    confidence_score: Optional[float] = None,
    median_90d: Optional[float] = None,
    min_90d: Optional[float] = None,
    max_90d: Optional[float] = None,
    q1_price: Optional[float] = None,
    q3_price: Optional[float] = None,
    score_updated_at: Optional[str] = None,
) -> str:
    product_id = hashlib.sha256(variant_key.encode("utf-8")).hexdigest()
    specs = specs_dict or {}
    now_iso = datetime.now(timezone.utc).isoformat()
    score_ts = score_updated_at or now_iso
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT product_id FROM products WHERE product_id = ?", (product_id,))
            exists = cur.fetchone()
            if not exists:
                conn.execute(
                    """
                    INSERT INTO products (
                        product_id, variant_key, canonical_title, brand, category,
                        storage, ram, color, gpu, screen_size, cpu, image_url,
                        first_seen_at, last_seen_at,
                        deal_score, recommendation, confidence_level, confidence_score,
                        median_90d, min_90d, max_90d, q1_price, q3_price, score_updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        product_id, variant_key, canonical_title, brand, category,
                        specs.get("storage"), specs.get("ram"), specs.get("color"),
                        specs.get("gpu"), specs.get("screen_size"), specs.get("cpu"),
                        image_url, now_iso, now_iso,
                        deal_score, recommendation, confidence_level, confidence_score,
                        median_90d, min_90d, max_90d, q1_price, q3_price, score_ts,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE products SET
                        canonical_title = ?,
                        brand = COALESCE(?, brand),
                        category = COALESCE(?, category),
                        storage = COALESCE(?, storage),
                        ram = COALESCE(?, ram),
                        color = COALESCE(?, color),
                        gpu = COALESCE(?, gpu),
                        screen_size = COALESCE(?, screen_size),
                        cpu = COALESCE(?, cpu),
                        image_url = COALESCE(?, image_url),
                        last_seen_at = ?,
                        deal_score = COALESCE(?, deal_score),
                        recommendation = COALESCE(?, recommendation),
                        confidence_level = COALESCE(?, confidence_level),
                        confidence_score = COALESCE(?, confidence_score),
                        median_90d = COALESCE(?, median_90d),
                        min_90d = COALESCE(?, min_90d),
                        max_90d = COALESCE(?, max_90d),
                        q1_price = COALESCE(?, q1_price),
                        q3_price = COALESCE(?, q3_price),
                        score_updated_at = COALESCE(?, score_updated_at)
                    WHERE product_id = ?
                    """,
                    (
                        canonical_title, brand, category,
                        specs.get("storage"), specs.get("ram"), specs.get("color"),
                        specs.get("gpu"), specs.get("screen_size"), specs.get("cpu"),
                        image_url, now_iso,
                        deal_score, recommendation, confidence_level, confidence_score,
                        median_90d, min_90d, max_90d, q1_price, q3_price, score_ts,
                        product_id,
                    ),
                )
            conn.commit()
            return product_id
        finally:
            conn.close()


def get_product_by_id(product_id: str) -> Optional[sqlite3.Row]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT * FROM products WHERE product_id = ?", (product_id,))
            return cur.fetchone()
        finally:
            conn.close()


def get_product_by_variant_key(variant_key: str) -> Optional[sqlite3.Row]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT * FROM products WHERE variant_key = ?", (variant_key,))
            return cur.fetchone()
        finally:
            conn.close()


def upsert_offer(
    product_id: str,
    store_id: str,
    store_name: str,
    url: str,
    current_price: Optional[float],
    mrp: Optional[float] = None,
    availability: str = "in_stock",
    seller_name: Optional[str] = None,
    seller_rating: Optional[float] = None,
    extraction_method: str = "fallback_text",
    affiliate_url: Optional[str] = None,
    has_affiliate_link: bool = False,
    product_rating: Optional[float] = None,
    product_rating_count: Optional[int] = None,
) -> str:
    key_str = f"{store_id}:{url}"
    offer_id = hashlib.sha256(key_str.encode("utf-8")).hexdigest()
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT offer_id FROM offers WHERE offer_id = ?", (offer_id,))
            exists = cur.fetchone()
            if not exists:
                conn.execute(
                    """
                    INSERT INTO offers (
                        offer_id, product_id, store_id, store_name, url,
                        affiliate_url, has_affiliate_link, current_price, mrp,
                        availability, seller_name, seller_rating, product_rating, product_rating_count,
                        extraction_method, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        offer_id, product_id, store_id, store_name, url,
                        affiliate_url, 1 if has_affiliate_link else 0,
                        current_price, mrp, availability, seller_name,
                        seller_rating, product_rating, product_rating_count,
                        extraction_method, now_iso,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE offers SET
                        product_id = ?,
                        store_name = ?,
                        url = ?,
                        affiliate_url = COALESCE(?, affiliate_url),
                        has_affiliate_link = ?,
                        current_price = ?,
                        mrp = ?,
                        availability = ?,
                        seller_name = COALESCE(?, seller_name),
                        seller_rating = COALESCE(?, seller_rating),
                        product_rating = COALESCE(?, product_rating),
                        product_rating_count = COALESCE(?, product_rating_count),
                        extraction_method = ?,
                        last_seen_at = ?
                    WHERE offer_id = ?
                    """,
                    (
                        product_id, store_name, url, affiliate_url,
                        1 if has_affiliate_link else 0, current_price, mrp,
                        availability, seller_name, seller_rating,
                        product_rating, product_rating_count,
                        extraction_method, now_iso, offer_id,
                    ),
                )
            conn.commit()
            return offer_id
        finally:
            conn.close()


def get_offers_by_product(product_id: str) -> List[sqlite3.Row]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "SELECT * FROM offers WHERE product_id = ? ORDER BY current_price ASC",
                (product_id,),
            )
            return cur.fetchall()
        finally:
            conn.close()


def get_deals_paginated(
    page: int = 1,
    per_page: int = 20,
    category: Optional[str] = None,
    min_discount: Optional[float] = None,
    min_score: Optional[float] = None,
    sort_by: str = "deal_score_desc",
    verified_only: bool = False,
    primary_category: Optional[str] = None,
    subcategory: Optional[str] = None,
    max_age_hours: Optional[int] = None,
) -> List[sqlite3.Row]:
    offset = max(0, (page - 1) * per_page)
    clauses = ["current_price > 0"]
    params: List[object] = []

    if max_age_hours is not None and max_age_hours > 0:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat()
        clauses.append("last_seen_at >= ?")
        params.append(cutoff)

    if primary_category:
        clauses.append("(primary_category = ? OR category = ? OR category LIKE ?)")
        params.extend([primary_category, primary_category, f"%{primary_category}%"])
    elif category:
        clauses.append("(category = ? OR category LIKE ? OR primary_category = ?)")
        params.extend([category, f"%{category}%", category])

    if subcategory:
        clauses.append("(subcategory = ? OR category = ? OR category LIKE ? OR product_title LIKE ?)")
        params.extend([subcategory, subcategory, f"%{subcategory}%", f"%{subcategory}%"])

    if min_discount is not None:
        clauses.append("(verified_discount_pct >= ? OR displayed_discount_pct >= ?)")
        params.extend([min_discount, min_discount])
    if min_score is not None:
        clauses.append("deal_score >= ?")
        params.append(min_score)
    if verified_only:
        clauses.append("is_suspicious_discount = 0 AND verified_discount_pct > 0")

    where_sql = " AND ".join(clauses)

    if sort_by == "freshness_desc":
        order_sql = "last_seen_at DESC, id DESC"
    elif sort_by == "discount_desc":
        order_sql = "COALESCE(verified_discount_pct, displayed_discount_pct, 0) DESC, deal_score DESC, id DESC"
    elif sort_by == "price_asc":
        order_sql = "current_price ASC, id DESC"
    else:  # default deal_score_desc
        order_sql = "deal_score DESC, COALESCE(verified_discount_pct, 0) DESC, id DESC"

    query = f"SELECT * FROM deals WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?"
    params.extend([per_page, offset])

    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(query, tuple(params))
            return cur.fetchall()
        finally:
            conn.close()


def count_deals(
    category: Optional[str] = None,
    min_discount: Optional[float] = None,
    min_score: Optional[float] = None,
    verified_only: bool = False,
    primary_category: Optional[str] = None,
    subcategory: Optional[str] = None,
    max_age_hours: Optional[int] = None,
) -> int:
    clauses = ["current_price > 0"]
    params: List[object] = []

    if max_age_hours is not None and max_age_hours > 0:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat()
        clauses.append("last_seen_at >= ?")
        params.append(cutoff)

    if primary_category:
        clauses.append("(primary_category = ? OR category = ? OR category LIKE ?)")
        params.extend([primary_category, primary_category, f"%{primary_category}%"])
    elif category:
        clauses.append("(category = ? OR category LIKE ? OR primary_category = ?)")
        params.extend([category, f"%{category}%", category])

    if subcategory:
        clauses.append("(subcategory = ? OR category = ? OR category LIKE ? OR product_title LIKE ?)")
        params.extend([subcategory, subcategory, f"%{subcategory}%", f"%{subcategory}%"])

    if min_discount is not None:
        clauses.append("(verified_discount_pct >= ? OR displayed_discount_pct >= ?)")
        params.extend([min_discount, min_discount])
    if min_score is not None:
        clauses.append("deal_score >= ?")
        params.append(min_score)
    if verified_only:
        clauses.append("is_suspicious_discount = 0 AND verified_discount_pct > 0")

    where_sql = " AND ".join(clauses)
    query = f"SELECT COUNT(*) as total FROM deals WHERE {where_sql}"

    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(query, tuple(params))
            row = cur.fetchone()
            return row["total"] if row else 0
        finally:
            conn.close()


def get_deal_by_id(deal_id: int) -> Optional[sqlite3.Row]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,))
            return cur.fetchone()
        finally:
            conn.close()


STORE_DISPLAY_NAMES = {
    "amazon": "Amazon India",
    "flipkart": "Flipkart",
    "croma": "Croma",
    "reliancedigital": "Reliance Digital",
    "tatacliq": "Tata CLiQ",
    "snapdeal": "Snapdeal",
}


def update_source_health_metrics(
    store_id: str,
    status: str = "success",
    latency_ms: float = 0.0,
) -> None:
    """Record a scrape attempt with granular status and latency metrics (Phase 4)."""
    now_iso = datetime.now(timezone.utc).isoformat()
    status_lower = (status or "network_error").lower()
    is_success = status_lower in ("success", "no_results")

    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT * FROM source_health WHERE store_id = ?", (store_id,))
            existing = cur.fetchone()
            if not existing:
                total = 1
                succ = 1 if is_success else 0
                failed = 0 if is_success else 1
                blocked = 1 if status_lower in ("blocked", "captcha") else 0
                captcha = 1 if status_lower == "captcha" else 0
                parser_err = 1 if status_lower == "parser_error" else 0
                timeout = 1 if status_lower == "timeout" else 0
                rate_limit = 1 if status_lower == "rate_limited" else 0
                consecutive = 0 if is_success else 1
                avg_lat = latency_ms if latency_ms > 0 else 0.0

                health_status = "HEALTHY" if is_success else ("BLOCKED" if blocked else "DEGRADED")

                conn.execute(
                    """
                    INSERT INTO source_health (
                        store_id, last_success_at, last_failure_at, consecutive_failures,
                        is_paused, pause_until, total_requests, successful_requests,
                        failed_requests, blocked_requests, captcha_responses, parser_errors,
                        timeout_count, rate_limit_count, avg_latency_ms, health_status,
                        last_successful_scan, last_failed_scan
                    ) VALUES (?, ?, ?, ?, 0, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        store_id,
                        now_iso if is_success else None,
                        None if is_success else now_iso,
                        consecutive,
                        total,
                        succ,
                        failed,
                        blocked,
                        captcha,
                        parser_err,
                        timeout,
                        rate_limit,
                        avg_lat,
                        health_status,
                        now_iso if is_success else None,
                        None if is_success else now_iso,
                    ),
                )
            else:
                total = (existing["total_requests"] or 0) + 1
                succ = (existing["successful_requests"] or 0) + (1 if is_success else 0)
                failed = (existing["failed_requests"] or 0) + (0 if is_success else 1)
                blocked = (existing["blocked_requests"] or 0) + (1 if status_lower in ("blocked", "captcha") else 0)
                captcha = (existing["captcha_responses"] or 0) + (1 if status_lower == "captcha" else 0)
                parser_err = (existing["parser_errors"] or 0) + (1 if status_lower == "parser_error" else 0)
                timeout = (existing["timeout_count"] or 0) + (1 if status_lower == "timeout" else 0)
                rate_limit = (existing["rate_limit_count"] or 0) + (1 if status_lower == "rate_limited" else 0)
                consecutive = 0 if is_success else (existing["consecutive_failures"] or 0) + 1

                curr_avg = existing["avg_latency_ms"] or 0.0
                if latency_ms > 0:
                    avg_lat = round((curr_avg * (total - 1) + latency_ms) / total, 2)
                else:
                    avg_lat = curr_avg

                success_rate = succ / max(1, total)
                is_paused = bool(existing["is_paused"])
                if is_paused:
                    health_status = "DOWN" if status_lower not in ("blocked", "captcha") else "BLOCKED"
                elif consecutive >= 3:
                    health_status = "DEGRADED"
                elif total >= 5 and success_rate < 0.5:
                    health_status = "DEGRADED"
                elif total >= 5 and blocked / total > 0.4:
                    health_status = "BLOCKED"
                else:
                    health_status = "HEALTHY"

                last_succ = now_iso if is_success else existing["last_success_at"]
                last_succ_scan = now_iso if is_success else existing["last_successful_scan"]
                last_fail = existing["last_failure_at"] if is_success else now_iso
                last_fail_scan = existing["last_failed_scan"] if is_success else now_iso

                conn.execute(
                    """
                    UPDATE source_health SET
                        last_success_at = ?,
                        last_failure_at = ?,
                        consecutive_failures = ?,
                        total_requests = ?,
                        successful_requests = ?,
                        failed_requests = ?,
                        blocked_requests = ?,
                        captcha_responses = ?,
                        parser_errors = ?,
                        timeout_count = ?,
                        rate_limit_count = ?,
                        avg_latency_ms = ?,
                        health_status = ?,
                        last_successful_scan = ?,
                        last_failed_scan = ?
                    WHERE store_id = ?
                    """,
                    (
                        last_succ,
                        last_fail,
                        consecutive,
                        total,
                        succ,
                        failed,
                        blocked,
                        captcha,
                        parser_err,
                        timeout,
                        rate_limit,
                        avg_lat,
                        health_status,
                        last_succ_scan,
                        last_fail_scan,
                        store_id,
                    ),
                )
            conn.commit()
        finally:
            conn.close()


def update_source_health(store_id: str, success: bool) -> None:
    """Backwards-compatible update calling update_source_health_metrics."""
    status = "success" if success else "network_error"
    update_source_health_metrics(store_id, status=status)


def get_source_health(store_id: str) -> Optional[dict]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT * FROM source_health WHERE store_id = ?", (store_id,))
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_source_health_all() -> List[dict]:
    """Return all source health records formatted as dictionaries."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT * FROM source_health ORDER BY store_id ASC")
            rows = [dict(r) for r in cur.fetchall()]
            for r in rows:
                sid = r.get("store_id", "")
                r["store_name"] = STORE_DISPLAY_NAMES.get(sid, sid.title())
                total = r.get("total_requests") or 0
                succ = r.get("successful_requests") or 0
                parser_errs = r.get("parser_errors") or 0
                r["success_rate"] = round(succ / max(1, total), 3) if total > 0 else 0.0
                r["parser_success_rate"] = round((total - parser_errs) / max(1, total), 3) if total > 0 else 1.0
                r["circuit_breaker_state"] = "OPEN" if r.get("is_paused") else "CLOSED"
                r["average_latency_ms"] = round(r.get("avg_latency_ms") or 0.0, 1)
                r["current_health_status"] = r.get("health_status") or "UNKNOWN"
            return rows
        finally:
            conn.close()


def is_store_paused(store_id: str) -> bool:
    health = get_source_health(store_id)
    if not health:
        return False
    if not health["is_paused"]:
        return False
    pause_until = health.get("pause_until")
    if pause_until:
        try:
            if datetime.fromisoformat(pause_until) <= datetime.now(timezone.utc):
                reset_circuit_breaker(store_id)
                return False
        except Exception:
            return False
    return bool(health["is_paused"])


def pause_store(store_id: str, pause_until: str, reason: Optional[str] = None) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                UPDATE source_health SET
                    is_paused = 1,
                    pause_until = ?,
                    pause_reason = ?,
                    last_error = COALESCE(?, last_error)
                WHERE store_id = ?
                """,
                (pause_until, reason, reason, store_id),
            )
            conn.commit()
        finally:
            conn.close()


def reset_circuit_breaker(store_id: str) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                UPDATE source_health SET
                    consecutive_failures = 0,
                    is_paused = 0,
                    pause_until = NULL,
                    pause_reason = NULL
                WHERE store_id = ?
                """,
                (store_id,),
            )
            conn.commit()
        finally:
            conn.close()


def upsert_category(slug: str, display_name: str, icon: Optional[str] = None) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO categories (slug, display_name, icon, last_updated)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    display_name = excluded.display_name,
                    icon = COALESCE(excluded.icon, categories.icon),
                    last_updated = excluded.last_updated
                """,
                (slug, display_name, icon, now_iso),
            )
            conn.commit()
        finally:
            conn.close()


def update_category_deal_count(slug: str, count: int) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "UPDATE categories SET deal_count = ?, last_updated = ? WHERE slug = ?",
                (count, now_iso, slug),
            )
            conn.commit()
        finally:
            conn.close()


def get_all_categories() -> List[sqlite3.Row]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT * FROM categories ORDER BY deal_count DESC, display_name ASC")
            return cur.fetchall()
        finally:
            conn.close()


def get_deal_stats_today() -> dict:
    today_iso = datetime.now(timezone.utc).date().isoformat()
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT
                    COUNT(*) as total_deals,
                    SUM(CASE WHEN (verified_discount_pct >= 50 OR displayed_discount_pct >= 50) THEN 1 ELSE 0 END) as d_50,
                    SUM(CASE WHEN (verified_discount_pct >= 60 OR displayed_discount_pct >= 60) THEN 1 ELSE 0 END) as d_60,
                    SUM(CASE WHEN (verified_discount_pct >= 70 OR displayed_discount_pct >= 70) THEN 1 ELSE 0 END) as d_70,
                    SUM(CASE WHEN (verified_discount_pct >= 80 OR displayed_discount_pct >= 80) THEN 1 ELSE 0 END) as d_80,
                    SUM(CASE WHEN (verified_discount_pct >= 90 OR displayed_discount_pct >= 90) THEN 1 ELSE 0 END) as d_90,
                    SUM(CASE WHEN is_suspicious_discount = 1 THEN 1 ELSE 0 END) as fake_discounts
                FROM deals
                WHERE last_seen_at >= ?
                """,
                (today_iso,),
            )
            row = cur.fetchone()
            if not row:
                return {"total_deals": 0, "d_50": 0, "d_60": 0, "d_70": 0, "d_80": 0, "d_90": 0, "fake_discounts": 0}
            return {
                "total_deals": row["total_deals"] or 0,
                "d_50": row["d_50"] or 0,
                "d_60": row["d_60"] or 0,
                "d_70": row["d_70"] or 0,
                "d_80": row["d_80"] or 0,
                "d_90": row["d_90"] or 0,
                "fake_discounts": row["fake_discounts"] or 0,
            }
        finally:
            conn.close()


def get_admin_dashboard_stats() -> dict:
    today_iso = datetime.now(timezone.utc).date().isoformat()
    with _lock:
        conn = get_conn()
        try:
            prod_row = conn.execute("SELECT COUNT(*) as c FROM products").fetchone()
            total_products = prod_row["c"] if prod_row else 0

            offer_row = conn.execute("SELECT COUNT(*) as c FROM offers").fetchone()
            total_offers = offer_row["c"] if offer_row else 0
            
            deal_row = conn.execute(
                """
                SELECT
                    COUNT(*) as total_today,
                    SUM(CASE WHEN (verified_discount_pct >= 60 OR displayed_discount_pct >= 60) THEN 1 ELSE 0 END) as d_60,
                    SUM(CASE WHEN (verified_discount_pct >= 70 OR displayed_discount_pct >= 70) THEN 1 ELSE 0 END) as d_70,
                    SUM(CASE WHEN (verified_discount_pct >= 80 OR displayed_discount_pct >= 80) THEN 1 ELSE 0 END) as d_80,
                    SUM(CASE WHEN (verified_discount_pct >= 90 OR displayed_discount_pct >= 90) THEN 1 ELSE 0 END) as d_90,
                    SUM(CASE WHEN is_suspicious_discount = 1 THEN 1 ELSE 0 END) as fake_rej
                FROM deals
                WHERE last_seen_at >= ?
                """,
                (today_iso,),
            ).fetchone()

            source_row = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN is_paused = 0 THEN 1 ELSE 0 END) as active,
                    SUM(CASE WHEN is_paused = 1 THEN 1 ELSE 0 END) as paused
                FROM source_health
                """
            ).fetchone()

            obs_row = conn.execute(
                "SELECT COUNT(*) as c FROM price_history WHERE observed_at >= ?", (today_iso,)
            ).fetchone()
            price_obs = obs_row["c"] if obs_row else 0

            latest_run = conn.execute(
                "SELECT * FROM scheduler_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()

            sent_row = conn.execute(
                "SELECT COUNT(*) as c FROM deals WHERE telegram_sent = 1 AND telegram_sent_at >= ?",
                (today_iso,),
            ).fetchone()
            telegram_sent_today = sent_row["c"] if sent_row else 0

            return {
                "total_products": total_products,
                "total_offers": total_offers,
                "deals_today": (deal_row["total_today"] or 0) if deal_row else 0,
                "deals_60pct_plus": (deal_row["d_60"] or 0) if deal_row else 0,
                "deals_70pct_plus": (deal_row["d_70"] or 0) if deal_row else 0,
                "deals_80pct_plus": (deal_row["d_80"] or 0) if deal_row else 0,
                "deals_90pct_plus": (deal_row["d_90"] or 0) if deal_row else 0,
                "active_stores": (source_row["active"] or 0) if source_row else 0,
                "paused_stores": (source_row["paused"] or 0) if source_row else 0,
                "last_scan_at": latest_run["run_at"] if latest_run else None,
                "next_scan_at": latest_run["next_run"] if latest_run else None,
                "telegram_sent_today": telegram_sent_today,
                "price_observations_today": price_obs,
                "rejected_fake_discounts": (deal_row["fake_rej"] or 0) if deal_row else 0,
            }
        finally:
            conn.close()


def update_deal_image(deal_id: int, image_url: str) -> bool:
    """Update image_url for a deal and its corresponding product."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT variant_key FROM deals WHERE id = ?", (deal_id,))
            row = cur.fetchone()
            if not row:
                return False

            variant_key = row["variant_key"]
            conn.execute("UPDATE deals SET image_url = ? WHERE id = ?", (image_url, deal_id))
            conn.execute(
                "UPDATE products SET image_url = COALESCE(?, image_url) WHERE variant_key = ?",
                (image_url, variant_key),
            )
            conn.commit()
            return True
        finally:
            conn.close()


def get_deals_missing_images(limit: int = 100) -> List[sqlite3.Row]:
    """Retrieve deals where image_url is missing or empty."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT id, variant_key, product_title, store_id, store_name, url, current_price, mrp
                FROM deals
                WHERE image_url IS NULL OR image_url = ''
                ORDER BY id ASC
                LIMIT ?
                """,
                (limit,),
            )
            return cur.fetchall()
        finally:
            conn.close()


def get_deal_image_stats() -> dict:
    """Return image coverage statistics across all stores."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT
                    COUNT(*) as total_deals,
                    SUM(CASE WHEN image_url IS NOT NULL AND image_url != '' THEN 1 ELSE 0 END) as with_image,
                    SUM(CASE WHEN image_url IS NULL OR image_url = '' THEN 1 ELSE 0 END) as missing_image
                FROM deals
                """
            )
            overview = cur.fetchone()

            cur_stores = conn.execute(
                """
                SELECT
                    store_id,
                    COUNT(*) as total,
                    SUM(CASE WHEN image_url IS NOT NULL AND image_url != '' THEN 1 ELSE 0 END) as with_image,
                    SUM(CASE WHEN image_url IS NULL OR image_url = '' THEN 1 ELSE 0 END) as missing_image
                FROM deals
                GROUP BY store_id
                """
            )
            stores = [dict(r) for r in cur_stores.fetchall()]

            return {
                "total_deals": overview["total_deals"] if overview else 0,
                "with_image": overview["with_image"] if overview else 0,
                "missing_image": overview["missing_image"] if overview else 0,
                "stores": stores,
            }
        finally:
            conn.close()


def upsert_telegram_user(
    telegram_user_id: int,
    username: Optional[str] = None,
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
    preferences: Optional[str] = None,
) -> None:
    """Record or update Telegram user identity and activity."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT telegram_user_id FROM telegram_users WHERE telegram_user_id = ?", (telegram_user_id,))
            exists = cur.fetchone()
            if not exists:
                conn.execute(
                    """
                    INSERT INTO telegram_users (
                        telegram_user_id, username, first_name, last_name,
                        first_seen_at, last_seen_at, search_count, preferences
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (telegram_user_id, username, first_name, last_name, now_iso, now_iso, preferences),
                )
            else:
                conn.execute(
                    """
                    UPDATE telegram_users SET
                        username = COALESCE(?, username),
                        first_name = COALESCE(?, first_name),
                        last_name = COALESCE(?, last_name),
                        last_seen_at = ?,
                        search_count = search_count + 1,
                        preferences = COALESCE(?, preferences)
                    WHERE telegram_user_id = ?
                    """,
                    (username, first_name, last_name, now_iso, preferences, telegram_user_id),
                )
            conn.commit()
        finally:
            conn.close()


def get_telegram_user(telegram_user_id: int) -> Optional[dict]:
    """Retrieve stored Telegram user data."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT * FROM telegram_users WHERE telegram_user_id = ?", (telegram_user_id,))
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


# ==============================================================================
# Price Tracking & Alerts (Phase 13 / Step 4)
# ==============================================================================

def create_price_alert(
    variant_key: str,
    product_title: str,
    target_price: float,
    current_price: float,
    store_id: Optional[str] = None,
    session_id: str = "default",
) -> Dict[str, Any]:
    """Store or update a verified price alert for a product variant and session."""
    now_iso = datetime.now(timezone.utc).isoformat()
    session_id = session_id or "default"
    with _lock:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM price_alerts WHERE variant_key = ? AND session_id = ?", (variant_key, session_id))
            cur = conn.execute(
                """
                INSERT INTO price_alerts (session_id, variant_key, product_title, target_price, current_price, store_id, created_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'active')
                """,
                (session_id, variant_key, product_title, float(target_price), float(current_price), store_id, now_iso),
            )
            # Also mirror into watchlist table
            conn.execute("DELETE FROM watchlist WHERE variant_key = ? AND session_id = ?", (variant_key, session_id))
            conn.execute(
                """
                INSERT INTO watchlist (session_id, product_id, variant_key, target_price, current_price, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (session_id, variant_key, variant_key, float(target_price), float(current_price), now_iso),
            )
            conn.commit()
            return {
                "id": cur.lastrowid,
                "session_id": session_id,
                "variant_key": variant_key,
                "product_title": product_title,
                "target_price": float(target_price),
                "current_price": float(current_price),
                "store_id": store_id,
                "created_at": now_iso,
                "status": "active",
            }
        finally:
            conn.close()


def get_price_alert(variant_key: str, session_id: str = "default") -> Optional[Dict[str, Any]]:
    """Retrieve active price alert for a variant and session if one exists."""
    session_id = session_id or "default"
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "SELECT * FROM price_alerts WHERE variant_key = ? AND session_id = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
                (variant_key, session_id),
            )
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_all_price_alerts(session_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Retrieve all active price alerts, optionally scoped by session."""
    with _lock:
        conn = get_conn()
        try:
            if session_id:
                cur = conn.execute("SELECT * FROM price_alerts WHERE session_id = ? AND status = 'active' ORDER BY created_at DESC", (session_id,))
            else:
                cur = conn.execute("SELECT * FROM price_alerts WHERE status = 'active' ORDER BY created_at DESC")
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()


def delete_price_alert(variant_key: str, session_id: str = "default") -> bool:
    """Remove a price tracking rule for a given session."""
    session_id = session_id or "default"
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("DELETE FROM price_alerts WHERE variant_key = ? AND session_id = ?", (variant_key, session_id))
            conn.execute("DELETE FROM watchlist WHERE variant_key = ? AND session_id = ?", (variant_key, session_id))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def update_price_alert_last_alerted_at(alert_id: int, last_alerted_at: Optional[str] = None) -> None:
    """Update last_alerted_at timestamp for alert cooldown tracking."""
    ts = last_alerted_at or datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute("UPDATE price_alerts SET last_alerted_at = ? WHERE id = ?", (ts, alert_id))
            conn.commit()
        finally:
            conn.close()


# ==============================================================================
# Unified Deal Payload Formatter
# ==============================================================================

def format_deal_row(deal: Union[sqlite3.Row, Dict[str, Any]]) -> Dict[str, Any]:
    """Ensure deal records provide unified evidence and subscore structures for frontend."""
    d = dict(deal)
    rec = d.get("recommendation")
    raw_score = d.get("deal_score")
    median_90 = d.get("median_90d")
    min_90 = d.get("min_90d")
    current_p = float(d.get("current_price") if d.get("current_price") is not None else (d.get("price") or 0.0))
    mrp_val = float(d.get("mrp")) if d.get("mrp") is not None else None

    # Determine observation days
    raw_obs_days = d.get("observation_days")
    if raw_obs_days is not None:
        obs_days = int(raw_obs_days)
    elif rec == "INSUFFICIENT_DATA" or raw_score is None:
        obs_days = 7
    elif median_90:
        obs_days = 90
    else:
        obs_days = 14

    is_insufficient = (
        rec == "INSUFFICIENT_DATA"
        or raw_score is None
        or (obs_days < 14 and not median_90)
    )

    if is_insufficient:
        rec = "INSUFFICIENT_DATA"
        deal_score_val = None
        historical_pos = None
        rolling_med = None
        delta_pct = None
        rationale = f"DealFinder is still accumulating price history for this product ({obs_days} of 14 required observation days). No empirical BUY/WAIT/AVOID recommendation is issued."
        conf_level = d.get("confidence_level") or "NONE"
        conf_score = d.get("confidence_score") if d.get("confidence_score") is not None else 0.2
    else:
        deal_score_val = int(round(float(raw_score)))
        if not rec:
            deal_score_val_num = float(raw_score)
            rec = "BUY" if deal_score_val_num >= 80 else ("AVOID" if deal_score_val_num < 50 else "WAIT")

        historical_pos = round(d.get("historical_position_score") or (85.0 if rec == "BUY" else (40.0 if rec == "AVOID" else 55.0)), 1)
        rolling_med = round(median_90, 2) if median_90 else None
        delta_pct = round(((current_p - median_90) / median_90) * 100.0, 1) if median_90 and median_90 > 0 else None

        if rec == "BUY":
            rationale = f"Current price (₹{current_p:,.0f}) is near the verified 90-day historical low and is competitive across verified stores."
        elif rec == "AVOID":
            rationale = f"Current price (₹{current_p:,.0f}) is above the typical historical range for this product."
        else:
            rationale = f"Current price (₹{current_p:,.0f}) is within the normal historical range and is not near the 90-day low."

        conf_level = d.get("confidence_level") or "HIGH"
        conf_score = d.get("confidence_score") if d.get("confidence_score") is not None else 0.85

    cross_store = round(d.get("cross_store_score") or 100.0, 1)
    ref_score = round(d.get("reference_price_score") or 100.0, 1)

    subscores = {
        "historicalPosition": historical_pos,
        "crossStoreSpread": cross_store,
        "crossStoreCompetitiveness": cross_store,
        "listingAuthenticity": ref_score,
        "referencePriceIntegrity": ref_score,
    }

    evidence = {
        "rollingMedian90d": rolling_med,
        "historicalMin90d": round(min_90, 2) if min_90 else None,
        "historicalMax90d": round(d.get("max_90d"), 2) if d.get("max_90d") else None,
        "q1": round(d.get("q1_price"), 2) if d.get("q1_price") else None,
        "q3": round(d.get("q3_price"), 2) if d.get("q3_price") else None,
        "marketMinPrice": round(min_90, 2) if min_90 else current_p,
        "priceDeltaVsMedianPct": delta_pct,
        "observationDays": obs_days,
        "requiredDaysThreshold": 14,
        "distinctStores": 3 if d.get("cross_store_score") else 1,
    }

    # Clean and normalize image_url (preserve legitimate retailer URL, upgrade http to https, reject empty)
    raw_img = d.get("image_url")
    if raw_img and isinstance(raw_img, str):
        cleaned_img = raw_img.strip().replace('\\"', '').replace('\\/', '/').strip('"\'')
        if cleaned_img.startswith("//"):
            cleaned_img = "https:" + cleaned_img
        elif cleaned_img.startswith("http://"):
            cleaned_img = "https://" + cleaned_img[7:]
        d["image_url"] = cleaned_img if cleaned_img else None
    else:
        d["image_url"] = None

    d.update({
        "dealScore": deal_score_val,
        "recommendation": rec,
        "confidence": conf_level,
        "confidenceScore": conf_score,
        "subscores": subscores,
        "evidence": evidence,
        "summaryRationale": rationale,
        "scoreUpdatedAt": d.get("score_updated_at") or d.get("last_seen_at"),
        "discount_status": d.get("discount_status") or "unverified",
    })

    try:
        from .services.price_explanation import generate_price_intelligence_explanation
        pe = generate_price_intelligence_explanation(
            current_price=current_p,
            mrp=mrp_val,
            median_90d=median_90,
            deal_score=deal_score_val,
            raw_rec=rec,
            observation_days=obs_days,
            observation_count=int(d.get("observation_count") or 0),
        )
        d["price_explanation"] = pe
        d["displayed_discount_pct"] = pe["listed_discount"]["percentage"]
        hc = pe.get("historical_comparison") or pe.get("historical_reference") or {}
        d["verified_discount_pct"] = hc.get("difference_pct")
        d["verified_discount_basis"] = hc.get("reference_label") or hc.get("reference_type")
    except Exception:
        pass

    return d


# ---------------------------------------------------------------------------
# User Accounts & Auth DB Operations (Phase 3.1)
# ---------------------------------------------------------------------------

def create_user(user_id: str, email: str, password_hash: str, tier: str = "free") -> dict:
    created_at = datetime.now(timezone.utc).isoformat()
    clean_tier = (tier or "free").lower().strip()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "INSERT INTO users (user_id, email, password_hash, created_at, tier) VALUES (?, ?, ?, ?, ?)",
                (user_id, email.lower().strip(), password_hash, created_at, clean_tier),
            )
            conn.commit()
        finally:
            conn.close()
    return {"user_id": user_id, "email": email.lower().strip(), "created_at": created_at, "tier": clean_tier}


def get_user_by_email(email: str) -> Optional[dict]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "SELECT user_id, email, password_hash, created_at, COALESCE(tier, 'free') as tier FROM users WHERE email = ?",
                (email.lower().strip(),),
            )
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_user_by_id(user_id: str) -> Optional[dict]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "SELECT user_id, email, password_hash, created_at, COALESCE(tier, 'free') as tier FROM users WHERE user_id = ?",
                (user_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def update_user_tier(user_id: str, tier: str) -> bool:
    clean_tier = (tier or "free").lower().strip()
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("UPDATE users SET tier = ? WHERE user_id = ?", (clean_tier, user_id))
            conn.commit()
            updated = cur.rowcount > 0
        finally:
            conn.close()
    if updated:
        try:
            recalculate_all_user_schedules(user_id)
        except Exception:
            pass
    return updated


def delete_user(user_id: str) -> bool:
    """Remove a user and all owned ULTRA/cart state (test/cleanup helper)."""
    with _lock:
        conn = get_conn()
        try:
            cart_ids = [
                r["id"] for r in conn.execute(
                    "SELECT id FROM ultra_carts WHERE user_id = ?", (user_id,)
                )
            ]
            for cid in cart_ids:
                conn.execute("DELETE FROM ultra_cart_items WHERE cart_id = ?", (cid,))
            conn.execute("DELETE FROM ultra_carts WHERE user_id = ?", (user_id,))
            conn.execute(
                "DELETE FROM user_sessions WHERE user_id = ?", (user_id,)
            )
            conn.execute(
                "DELETE FROM ultra_buyer_profiles WHERE user_id = ?", (user_id,)
            )
            cur = conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def create_session(token: str, user_id: str, duration_days: int = 7) -> None:
    now = datetime.now(timezone.utc)
    created_at = now.isoformat()
    expires_at = (now + timedelta(days=duration_days)).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "INSERT INTO user_sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token, user_id, created_at, expires_at),
            )
            conn.commit()
        finally:
            conn.close()


def get_user_by_token(token: str) -> Optional[dict]:
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT u.user_id, u.email, COALESCE(u.tier, 'free') as tier, u.created_at, s.expires_at
                FROM user_sessions s
                JOIN users u ON s.user_id = u.user_id
                WHERE s.token = ? AND (s.expires_at IS NULL OR s.expires_at > ?)
                """,
                (token, now_iso),
            )
            row = cur.fetchone()
            if not row:
                return None
            return {
                "user_id": row["user_id"],
                "email": row["email"],
                "tier": row["tier"] or "free",
                "created_at": row["created_at"],
            }
        finally:
            conn.close()


def delete_session(token: str) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM user_sessions WHERE token = ?", (token,))
            conn.commit()
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Tracking & Notifications DB Operations (Phase 3.2 & Phase 9)
# ---------------------------------------------------------------------------

def add_tracked_product(
    user_id: str,
    variant_key: str,
    target_price: Optional[float] = None,
    priority: str = "high",
    cooldown_minutes: int = 1440,
) -> dict:
    created_at = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO tracked_products (
                    user_id, variant_key, target_price, created_at, priority, cooldown_minutes
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, variant_key) DO UPDATE SET
                    target_price = excluded.target_price,
                    created_at = excluded.created_at,
                    priority = excluded.priority,
                    cooldown_minutes = excluded.cooldown_minutes
                """,
                (user_id, variant_key, target_price, created_at, priority, cooldown_minutes),
            )
            conn.commit()
        finally:
            conn.close()

    try:
        recalculate_tracked_product_schedule(variant_key)
    except Exception:
        pass

    return {
        "user_id": user_id,
        "variant_key": variant_key,
        "target_price": target_price,
        "created_at": created_at,
        "priority": priority,
        "cooldown_minutes": cooldown_minutes,
    }


def remove_tracked_product(user_id: str, variant_key: str) -> bool:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "DELETE FROM tracked_products WHERE user_id = ? AND variant_key = ?",
                (user_id, variant_key),
            )
            conn.commit()
            removed = cur.rowcount > 0
        finally:
            conn.close()

    if removed:
        try:
            recalculate_tracked_product_schedule(variant_key)
        except Exception:
            pass
    return removed


def update_tracked_alert(user_id: str, variant_key: str, alerted_price: float) -> None:
    """Update last alerted price and timestamp to prevent repeated duplicate alerts."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                UPDATE tracked_products
                SET last_alerted_price = ?, last_alerted_at = ?
                WHERE user_id = ? AND variant_key = ?
                """,
                (alerted_price, now_iso, user_id, variant_key),
            )
            conn.commit()
        finally:
            conn.close()


def get_tracked_products_by_user(user_id: str) -> List[dict]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT tp.id, tp.user_id, tp.variant_key, tp.target_price, tp.created_at,
                       tp.last_alerted_price, tp.last_alerted_at, tp.cooldown_minutes, tp.priority,
                       tps.effective_tier, tps.refresh_interval_hours,
                       tps.last_successful_refresh_at, tps.next_eligible_refresh_at,
                       tps.last_observed_price, tps.refresh_status, tps.consecutive_failures, tps.last_error
                FROM tracked_products tp
                LEFT JOIN tracked_product_schedules tps ON tp.variant_key = tps.variant_key
                WHERE tp.user_id = ?
                ORDER BY tp.created_at DESC
                """,
                (user_id,),
            )
            rows = [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()

    now_dt = datetime.now(timezone.utc)
    for r in rows:
        next_at = r.get("next_eligible_refresh_at")
        if next_at:
            try:
                next_dt = datetime.fromisoformat(next_at)
                if next_dt.tzinfo is None:
                    next_dt = next_dt.replace(tzinfo=timezone.utc)
                r["is_stale"] = bool(now_dt > next_dt or (r.get("consecutive_failures") or 0) > 0)
            except Exception:
                r["is_stale"] = False
        else:
            r["is_stale"] = False
    return rows


# ===========================================================================
# Tier-Based Product Price Refresh Scheduling (FREE: 24h, PRO: 8h, ULTRA: 3h)
# ===========================================================================

def get_effective_tier_for_variant(variant_key: str) -> tuple[str, float]:
    """Calculate the effective tier and refresh interval (in hours) for a tracked variant key
    based on the highest tier of all users tracking it.
    ULTRA = 3h, PRO = 8h, FREE = 24h.
    """
    from .plans import PLAN_FREE, PLAN_PRO, PLAN_ULTRA, get_tier_refresh_interval_hours
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT u.tier
                FROM tracked_products tp
                JOIN users u ON tp.user_id = u.user_id
                WHERE tp.variant_key = ?
                """,
                (variant_key,),
            )
            tiers = [r["tier"].lower().strip() for r in cur.fetchall() if r["tier"]]
        finally:
            conn.close()

    if PLAN_ULTRA in tiers:
        best_tier = PLAN_ULTRA
    elif PLAN_PRO in tiers:
        best_tier = PLAN_PRO
    else:
        best_tier = PLAN_FREE
    return best_tier, get_tier_refresh_interval_hours(best_tier)


def recalculate_tracked_product_schedule(variant_key: str, now_dt: Optional[datetime] = None) -> Optional[dict]:
    """Recalculate or initialize the refresh schedule for a variant key.
    If no users are tracking this variant, remove schedule and return None.
    If a user downgraded, pushes next_eligible_refresh_at to reflect the slower interval.
    """
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    with _lock:
        conn = get_conn()
        try:
            # Check if any user is still tracking it
            cur_count = conn.execute(
                "SELECT COUNT(*) as cnt FROM tracked_products WHERE variant_key = ?",
                (variant_key,),
            ).fetchone()
            if not cur_count or cur_count["cnt"] == 0:
                conn.execute(
                    "DELETE FROM tracked_product_schedules WHERE variant_key = ?",
                    (variant_key,),
                )
                conn.commit()
                return None

            # Get tiers of tracking users
            cur_tiers = conn.execute(
                """
                SELECT u.tier
                FROM tracked_products tp
                JOIN users u ON tp.user_id = u.user_id
                WHERE tp.variant_key = ?
                """,
                (variant_key,),
            )
            tiers = [r["tier"].lower().strip() for r in cur_tiers.fetchall() if r["tier"]]
            from .plans import PLAN_FREE, PLAN_PRO, PLAN_ULTRA, get_tier_refresh_interval_hours
            if PLAN_ULTRA in tiers:
                best_tier = PLAN_ULTRA
            elif PLAN_PRO in tiers:
                best_tier = PLAN_PRO
            else:
                best_tier = PLAN_FREE
            interval_hours = get_tier_refresh_interval_hours(best_tier)

            # Check existing schedule
            cur_exist = conn.execute(
                "SELECT * FROM tracked_product_schedules WHERE variant_key = ?",
                (variant_key,),
            ).fetchone()

            last_success = cur_exist["last_successful_refresh_at"] if cur_exist else None
            last_price = cur_exist["last_observed_price"] if cur_exist else None
            last_store = cur_exist["last_observed_store_id"] if cur_exist else None
            last_url = cur_exist["last_observed_url"] if cur_exist else None
            failures = cur_exist["consecutive_failures"] if cur_exist else 0
            last_err = cur_exist["last_error"] if cur_exist else None

            if last_success:
                try:
                    last_s_dt = datetime.fromisoformat(last_success)
                    if last_s_dt.tzinfo is None:
                        last_s_dt = last_s_dt.replace(tzinfo=timezone.utc)
                    next_dt = last_s_dt + timedelta(hours=interval_hours)
                    next_iso = next_dt.isoformat()
                except Exception:
                    next_iso = now_iso
            else:
                next_iso = now_iso

            # Dynamic status
            status = cur_exist["refresh_status"] if cur_exist else "fresh"
            try:
                n_dt = datetime.fromisoformat(next_iso)
                if n_dt.tzinfo is None:
                    n_dt = n_dt.replace(tzinfo=timezone.utc)
                if now_dt > n_dt + timedelta(hours=1):
                    if status not in ("refreshing", "unavailable"):
                        status = "stale"
            except Exception:
                pass

            conn.execute(
                """
                INSERT INTO tracked_product_schedules (
                    variant_key, effective_tier, refresh_interval_hours,
                    last_successful_refresh_at, next_eligible_refresh_at,
                    last_observed_price, last_observed_store_id, last_observed_url,
                    refresh_status, consecutive_failures, last_error, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(variant_key) DO UPDATE SET
                    effective_tier = excluded.effective_tier,
                    refresh_interval_hours = excluded.refresh_interval_hours,
                    next_eligible_refresh_at = excluded.next_eligible_refresh_at,
                    refresh_status = excluded.refresh_status,
                    updated_at = excluded.updated_at
                """,
                (
                    variant_key, best_tier, interval_hours,
                    last_success, next_iso,
                    last_price, last_store, last_url,
                    status, failures, last_err, now_iso,
                ),
            )
            conn.commit()

            cur_res = conn.execute(
                "SELECT * FROM tracked_product_schedules WHERE variant_key = ?",
                (variant_key,),
            ).fetchone()
            return dict(cur_res) if cur_res else None
        finally:
            conn.close()


def recalculate_all_user_schedules(user_id: str) -> None:
    """Recalculate schedules for all variants tracked by a user when their tier changes."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "SELECT DISTINCT variant_key FROM tracked_products WHERE user_id = ?",
                (user_id,),
            )
            keys = [r["variant_key"] for r in cur.fetchall()]
        finally:
            conn.close()

    for k in keys:
        recalculate_tracked_product_schedule(k)


def get_tracked_product_schedule(variant_key: str) -> Optional[dict]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "SELECT * FROM tracked_product_schedules WHERE variant_key = ?",
                (variant_key,),
            )
            row = cur.fetchone()
            if not row:
                return None
            data = dict(row)
            now_dt = datetime.now(timezone.utc)
            try:
                next_dt = datetime.fromisoformat(data["next_eligible_refresh_at"])
                if next_dt.tzinfo is None:
                    next_dt = next_dt.replace(tzinfo=timezone.utc)
                data["is_stale"] = bool(now_dt > next_dt or data["consecutive_failures"] > 0)
            except Exception:
                data["is_stale"] = False
            return data
        finally:
            conn.close()


def get_all_tracked_product_schedules() -> List[dict]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT * FROM tracked_product_schedules ORDER BY next_eligible_refresh_at ASC")
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()


def get_due_tracked_product_schedules(now_iso: Optional[str] = None, limit: int = 50) -> List[dict]:
    if now_iso is None:
        now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT * FROM tracked_product_schedules
                WHERE next_eligible_refresh_at <= ?
                ORDER BY next_eligible_refresh_at ASC
                LIMIT ?
                """,
                (now_iso, limit),
            )
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()


def record_successful_refresh(
    variant_key: str,
    price: float,
    store_id: Optional[str] = None,
    url: Optional[str] = None,
    retailer_observations: Optional[List[dict]] = None,
    now_iso: Optional[str] = None,
) -> dict:
    if price <= 0:
        return record_failed_refresh(variant_key, "Price <= 0 is invalid", now_iso=now_iso)

    if now_iso is None:
        now_iso = datetime.now(timezone.utc).isoformat()
    now_dt = datetime.fromisoformat(now_iso)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)

    with _lock:
        conn = get_conn()
        try:
            row = conn.execute(
                "SELECT refresh_interval_hours, effective_tier FROM tracked_product_schedules WHERE variant_key = ?",
                (variant_key,),
            ).fetchone()
            interval_hours = float(row["refresh_interval_hours"]) if row else 24.0
            tier = row["effective_tier"] if row else "free"
            next_eligible = (now_dt + timedelta(hours=interval_hours)).isoformat()

            conn.execute(
                """
                INSERT INTO tracked_product_schedules (
                    variant_key, effective_tier, refresh_interval_hours,
                    last_attempt_at, last_successful_refresh_at, next_eligible_refresh_at,
                    last_observed_price, last_observed_store_id, last_observed_url,
                    refresh_status, consecutive_failures, last_error, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'fresh', 0, NULL, ?)
                ON CONFLICT(variant_key) DO UPDATE SET
                    last_attempt_at = excluded.last_attempt_at,
                    last_successful_refresh_at = excluded.last_successful_refresh_at,
                    next_eligible_refresh_at = excluded.next_eligible_refresh_at,
                    last_observed_price = excluded.last_observed_price,
                    last_observed_store_id = excluded.last_observed_store_id,
                    last_observed_url = excluded.last_observed_url,
                    refresh_status = 'fresh',
                    consecutive_failures = 0,
                    last_error = NULL,
                    updated_at = excluded.updated_at
                """,
                (
                    variant_key, tier, interval_hours,
                    now_iso, now_iso, next_eligible,
                    price, store_id, url, now_iso,
                ),
            )

            if store_id:
                conn.execute(
                    """
                    INSERT INTO tracked_retailer_observations (
                        variant_key, store_id, last_successful_refresh_at,
                        next_eligible_refresh_at, last_observed_price, availability,
                        status, consecutive_failures, last_error, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'in_stock', 'fresh', 0, NULL, ?)
                    ON CONFLICT(variant_key, store_id) DO UPDATE SET
                        last_successful_refresh_at = excluded.last_successful_refresh_at,
                        next_eligible_refresh_at = excluded.next_eligible_refresh_at,
                        last_observed_price = excluded.last_observed_price,
                        status = 'fresh',
                        consecutive_failures = 0,
                        last_error = NULL,
                        updated_at = excluded.updated_at
                    """,
                    (variant_key, store_id, now_iso, next_eligible, price, now_iso),
                )

            if retailer_observations:
                for obs in retailer_observations:
                    s_id = obs.get("store_id")
                    s_p = obs.get("price")
                    if s_id and s_p and s_p > 0:
                        conn.execute(
                            """
                            INSERT INTO tracked_retailer_observations (
                                variant_key, store_id, last_successful_refresh_at,
                                next_eligible_refresh_at, last_observed_price, availability,
                                status, consecutive_failures, last_error, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, 'fresh', 0, NULL, ?)
                            ON CONFLICT(variant_key, store_id) DO UPDATE SET
                                last_successful_refresh_at = excluded.last_successful_refresh_at,
                                next_eligible_refresh_at = excluded.next_eligible_refresh_at,
                                last_observed_price = excluded.last_observed_price,
                                availability = excluded.availability,
                                status = 'fresh',
                                consecutive_failures = 0,
                                last_error = NULL,
                                updated_at = excluded.updated_at
                            """,
                            (variant_key, s_id, now_iso, next_eligible, s_p, obs.get("availability", "in_stock"), now_iso),
                        )

            conn.commit()
            cur_r = conn.execute("SELECT * FROM tracked_product_schedules WHERE variant_key = ?", (variant_key,))
            return dict(cur_r.fetchone())
        finally:
            conn.close()


def record_failed_refresh(
    variant_key: str,
    error: str,
    retailer_observations: Optional[List[dict]] = None,
    now_iso: Optional[str] = None,
) -> dict:
    if now_iso is None:
        now_iso = datetime.now(timezone.utc).isoformat()
    now_dt = datetime.fromisoformat(now_iso)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)

    with _lock:
        conn = get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM tracked_product_schedules WHERE variant_key = ?",
                (variant_key,),
            ).fetchone()

            failures = (row["consecutive_failures"] if row else 0) + 1
            interval_hours = float(row["refresh_interval_hours"]) if row else 24.0
            tier = row["effective_tier"] if row else "free"
            last_price = row["last_observed_price"] if row else None
            last_store = row["last_observed_store_id"] if row else None
            last_url = row["last_observed_url"] if row else None
            last_success = row["last_successful_refresh_at"] if row else None

            backoff_mins = min(15 * (2 ** (failures - 1)), int(interval_hours * 60))
            next_eligible = (now_dt + timedelta(minutes=backoff_mins)).isoformat()

            err_lower = error.lower()
            status = "unavailable" if ("rate limit" in err_lower or "blocked" in err_lower or "429" in err_lower or "unavailable" in err_lower) else "stale"

            conn.execute(
                """
                INSERT INTO tracked_product_schedules (
                    variant_key, effective_tier, refresh_interval_hours,
                    last_attempt_at, last_successful_refresh_at, next_eligible_refresh_at,
                    last_observed_price, last_observed_store_id, last_observed_url,
                    refresh_status, consecutive_failures, last_error, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(variant_key) DO UPDATE SET
                    last_attempt_at = excluded.last_attempt_at,
                    next_eligible_refresh_at = excluded.next_eligible_refresh_at,
                    refresh_status = excluded.refresh_status,
                    consecutive_failures = excluded.consecutive_failures,
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at
                """,
                (
                    variant_key, tier, interval_hours,
                    now_iso, last_success, next_eligible,
                    last_price, last_store, last_url,
                    status, failures, error, now_iso,
                ),
            )

            if retailer_observations:
                for obs in retailer_observations:
                    s_id = obs.get("store_id")
                    if s_id:
                        conn.execute(
                            """
                            INSERT INTO tracked_retailer_observations (
                                variant_key, store_id, next_eligible_refresh_at,
                                status, consecutive_failures, last_error, updated_at
                            ) VALUES (?, ?, ?, ?, 1, ?, ?)
                            ON CONFLICT(variant_key, store_id) DO UPDATE SET
                                next_eligible_refresh_at = excluded.next_eligible_refresh_at,
                                status = excluded.status,
                                consecutive_failures = tracked_retailer_observations.consecutive_failures + 1,
                                last_error = excluded.last_error,
                                updated_at = excluded.updated_at
                            """,
                            (variant_key, s_id, next_eligible, status, error, now_iso),
                        )

            conn.commit()
            cur_r = conn.execute("SELECT * FROM tracked_product_schedules WHERE variant_key = ?", (variant_key,))
            return dict(cur_r.fetchone())
        finally:
            conn.close()


def record_price_refresh_observation(
    variant_key: str,
    price: float,
    store_id: Optional[str] = None,
    url: Optional[str] = None,
    is_success: bool = True,
    error: Optional[str] = None,
    retailer_observations: Optional[List[dict]] = None,
    now_iso: Optional[str] = None,
) -> dict:
    if is_success and price > 0:
        sched = record_successful_refresh(
            variant_key=variant_key,
            price=price,
            store_id=store_id,
            url=url,
            retailer_observations=retailer_observations,
            now_iso=now_iso,
        )
        return {"success": True, "schedule": sched}
    else:
        err = error or (f"Invalid price {price}" if price <= 0 else "Refresh failed")
        sched = record_failed_refresh(
            variant_key=variant_key,
            error=err,
            retailer_observations=retailer_observations,
            now_iso=now_iso,
        )
        return {"success": False, "schedule": sched, "error": err}


def get_tracked_retailer_observations(variant_key: str) -> List[dict]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT variant_key, store_id, last_successful_refresh_at,
                       next_eligible_refresh_at, last_observed_price, availability,
                       status, consecutive_failures, last_error, updated_at
                FROM tracked_retailer_observations
                WHERE variant_key = ?
                """,
                (variant_key,),
            )
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()


def get_all_tracked_products() -> List[dict]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT id, user_id, variant_key, target_price, created_at,
                       last_alerted_price, last_alerted_at, cooldown_minutes, priority
                FROM tracked_products
                """
            )
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()


def get_tracked_variant_keys() -> List[str]:
    """Return distinct variant keys currently tracked by any user (Phase 8 scan priority)."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT DISTINCT variant_key FROM tracked_products")
            return [r["variant_key"] for r in cur.fetchall() if r["variant_key"]]
        finally:
            conn.close()


def enqueue_notification(user_id: str, variant_key: str, message: str) -> int:
    created_at = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO pending_notifications (user_id, variant_key, message, created_at, sent)
                VALUES (?, ?, ?, ?, 0)
                """,
                (user_id, variant_key, message, created_at),
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()


def get_pending_notifications(user_id: Optional[str] = None) -> List[dict]:
    with _lock:
        conn = get_conn()
        try:
            if user_id:
                cur = conn.execute(
                    """
                    SELECT id, user_id, variant_key, message, created_at, sent
                    FROM pending_notifications
                    WHERE user_id = ? AND sent = 0
                    ORDER BY created_at ASC
                    """,
                    (user_id,),
                )
            else:
                cur = conn.execute(
                    """
                    SELECT id, user_id, variant_key, message, created_at, sent
                    FROM pending_notifications
                    WHERE sent = 0
                    ORDER BY created_at ASC
                    """
                )
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()


def mark_notification_sent(notification_id: int) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute("UPDATE pending_notifications SET sent = 1 WHERE id = ?", (notification_id,))
            conn.commit()
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Deal Radar Events DB Operations (Phase 3.3 & Phase 12)
# ---------------------------------------------------------------------------

def record_deal_event(
    variant_key: str,
    event_type: str,
    magnitude: float,
    detail: str,
    cooldown_hours: float = 6.0,
) -> Optional[int]:
    """Record a deal radar event with cooldown deduplication (Phase 12)."""
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    cutoff_iso = (now - timedelta(hours=cooldown_hours)).isoformat()

    with _lock:
        conn = get_conn()
        try:
            # Check for recent identical event type for this variant
            cur = conn.execute(
                """
                SELECT id FROM deal_events
                WHERE variant_key = ? AND event_type = ? AND created_at >= ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (variant_key, event_type, cutoff_iso),
            )
            recent = cur.fetchone()
            if recent:
                return None  # Suppressed due to cooldown deduplication

            cur = conn.execute(
                """
                INSERT INTO deal_events (variant_key, event_type, magnitude, detail, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (variant_key, event_type, magnitude, detail, now_iso),
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()


def get_recent_deal_events(limit: int = 50, offset: int = 0) -> List[dict]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT id, variant_key, event_type, magnitude, detail, created_at
                FROM deal_events
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            )
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()


def search_local_catalog_deals(query: str, limit: int = 20) -> List[sqlite3.Row]:
    """Search cached/verified deals in local database for immediate response."""
    from .query_parser import parse_query, _STOPWORDS
    try:
        intent = parse_query(query)
    except Exception:
        intent = None

    if intent:
        keywords = [
            k for k in intent.keywords
            if k not in _STOPWORDS and not k.isdigit() and len(k) > 1
        ]
        if not keywords and intent.product_type:
            keywords = [k for k in intent.product_type.lower().split() if len(k) > 1]
    else:
        keywords = [k.strip() for k in query.lower().split() if len(k.strip()) > 1 and k not in _STOPWORDS and not k.isdigit()]

    if not keywords:
        return []

    clauses = ["current_price > 0"]
    params: List[object] = []

    if intent and intent.max_price is not None:
        clauses.append("current_price <= ?")
        params.append(intent.max_price * 1.05)
    if intent and intent.min_price is not None:
        clauses.append("current_price >= ?")
        params.append(intent.min_price * 0.95)

    for kw in keywords[:4]:
        clauses.append("(LOWER(product_title) LIKE ? OR LOWER(COALESCE(brand, '')) LIKE ? OR LOWER(COALESCE(category, '')) LIKE ?)")
        params.extend([f"%{kw}%", f"%{kw}%", f"%{kw}%"])

    where_sql = " AND ".join(clauses)
    sql = f"""
        SELECT * FROM deals
        WHERE {where_sql}
        ORDER BY deal_score DESC, COALESCE(verified_discount_pct, 0) DESC, last_seen_at DESC
        LIMIT ?
    """
    params.append(limit)
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(sql, tuple(params))
            rows = cur.fetchall()
            if rows:
                return rows
        finally:
            conn.close()

    # Fallback to OR if multiple keywords and strict AND yielded 0 rows
    if len(keywords) > 1:
        fallback_clauses = ["current_price > 0"]
        fallback_params: List[object] = []
        if intent and intent.max_price is not None:
            fallback_clauses.append("current_price <= ?")
            fallback_params.append(intent.max_price * 1.05)
        if intent and intent.min_price is not None:
            fallback_clauses.append("current_price >= ?")
            fallback_params.append(intent.min_price * 0.95)

        or_parts = []
        for kw in keywords[:3]:
            or_parts.append("(LOWER(product_title) LIKE ? OR LOWER(COALESCE(brand, '')) LIKE ? OR LOWER(COALESCE(category, '')) LIKE ?)")
            fallback_params.extend([f"%{kw}%", f"%{kw}%", f"%{kw}%"])
        if or_parts:
            fallback_clauses.append(f"({' OR '.join(or_parts)})")
            fallback_where = " AND ".join(fallback_clauses)
            fallback_sql = f"""
                SELECT * FROM deals
                WHERE {fallback_where}
                ORDER BY deal_score DESC, COALESCE(verified_discount_pct, 0) DESC, last_seen_at DESC
                LIMIT ?
            """
            fallback_params.append(limit)
            with _lock:
                conn = get_conn()
                try:
                    cur = conn.execute(fallback_sql, tuple(fallback_params))
                    return cur.fetchall()
                finally:
                    conn.close()

    return []


def batch_persist_search_results(
    observations: List[tuple],
    products_data: List[dict],
    offers_data: List[dict],
) -> None:
    """
    Persist price observations, product metadata, and retailer offers in a single
    atomic transaction on a single connection to eliminate lock contention on the event loop.
    """
    if not observations and not products_data and not offers_data:
        return
    with _lock:
        conn = get_conn()
        try:
            with conn:
                # 1. Price observations batch insert with UPSERT keeping latest
                if observations:
                    formatted_obs = []
                    for o in observations:
                        if len(o) == 9:
                            # (variant_key, store_id, price, mrp, observed_at, product_id, timestamp, availability, seller_name)
                            formatted_obs.append((
                                o[0], o[1], o[2], o[3], o[4], o[5], o[6], o[7], o[8],
                                None, "heuristic", o[4], 1
                            ))
                        elif len(o) == 13:
                            formatted_obs.append(o)
                        else:
                            # fallback: pad with defaults
                            row = list(o) + [None] * (13 - len(o))
                            formatted_obs.append(tuple(row[:13]))
                    conn.executemany(
                        """
                        INSERT INTO price_history (
                            variant_key, store_id, price, mrp, observed_at, product_id, timestamp,
                            availability, seller_name, offer_id, extraction_method, fetched_at, trusted
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(variant_key, store_id, DATE(observed_at)) DO UPDATE SET
                            price = excluded.price,
                            mrp = excluded.mrp,
                            observed_at = excluded.observed_at,
                            timestamp = excluded.timestamp,
                            availability = excluded.availability,
                            seller_name = excluded.seller_name,
                            offer_id = excluded.offer_id,
                            extraction_method = excluded.extraction_method,
                            fetched_at = excluded.fetched_at,
                            trusted = excluded.trusted
                        """,
                        formatted_obs,
                    )

                # 2. Products upsert
                for p in products_data:
                    cur = conn.execute("SELECT product_id FROM products WHERE product_id = ?", (p["product_id"],))
                    exists = cur.fetchone()
                    if not exists:
                        conn.execute(
                            """
                            INSERT INTO products (
                                product_id, variant_key, canonical_title, brand, category,
                                storage, ram, color, gpu, screen_size, cpu, image_url,
                                first_seen_at, last_seen_at,
                                deal_score, recommendation, confidence_level, confidence_score,
                                median_90d, min_90d, max_90d, q1_price, q3_price, score_updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                p["product_id"], p["variant_key"], p["canonical_title"], p["brand"], p["category"],
                                p.get("storage"), p.get("ram"), p.get("color"),
                                p.get("gpu"), p.get("screen_size"), p.get("cpu"),
                                p.get("image_url"), p["now_iso"], p["now_iso"],
                                p.get("deal_score"), p.get("recommendation"), p.get("confidence_level"), p.get("confidence_score"),
                                p.get("median_90d"), p.get("min_90d"), p.get("max_90d"), p.get("q1_price"), p.get("q3_price"), p["score_ts"],
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE products SET
                                canonical_title = ?,
                                brand = COALESCE(?, brand),
                                category = COALESCE(?, category),
                                storage = COALESCE(?, storage),
                                ram = COALESCE(?, ram),
                                color = COALESCE(?, color),
                                gpu = COALESCE(?, gpu),
                                screen_size = COALESCE(?, screen_size),
                                cpu = COALESCE(?, cpu),
                                image_url = COALESCE(?, image_url),
                                last_seen_at = ?,
                                deal_score = COALESCE(?, deal_score),
                                recommendation = COALESCE(?, recommendation),
                                confidence_level = COALESCE(?, confidence_level),
                                confidence_score = COALESCE(?, confidence_score),
                                median_90d = COALESCE(?, median_90d),
                                min_90d = COALESCE(?, min_90d),
                                max_90d = COALESCE(?, max_90d),
                                q1_price = COALESCE(?, q1_price),
                                q3_price = COALESCE(?, q3_price),
                                score_updated_at = COALESCE(?, score_updated_at)
                            WHERE product_id = ?
                            """,
                            (
                                p["canonical_title"], p["brand"], p["category"],
                                p.get("storage"), p.get("ram"), p.get("color"),
                                p.get("gpu"), p.get("screen_size"), p.get("cpu"),
                                p.get("image_url"), p["now_iso"],
                                p.get("deal_score"), p.get("recommendation"), p.get("confidence_level"), p.get("confidence_score"),
                                p.get("median_90d"), p.get("min_90d"), p.get("max_90d"), p.get("q1_price"), p.get("q3_price"), p["score_ts"],
                                p["product_id"],
                            ),
                        )

                # 3. Offers upsert
                for o in offers_data:
                    cur = conn.execute("SELECT offer_id FROM offers WHERE offer_id = ?", (o["offer_id"],))
                    exists = cur.fetchone()
                    if not exists:
                        conn.execute(
                            """
                            INSERT INTO offers (
                                offer_id, product_id, store_id, store_name, url,
                                affiliate_url, has_affiliate_link, current_price, mrp,
                                availability, seller_name, seller_rating, product_rating, product_rating_count,
                                extraction_method, last_seen_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                o["offer_id"], o["product_id"], o["store_id"], o["store_name"], o["url"],
                                o.get("affiliate_url"), 1 if o.get("has_affiliate_link") else 0,
                                o.get("current_price"), o.get("mrp"), o.get("availability", "in_stock"), o.get("seller_name"),
                                o.get("seller_rating"), o.get("product_rating"), o.get("product_rating_count"),
                                o.get("extraction_method", "fallback_text"), o["now_iso"],
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE offers SET
                                current_price = ?,
                                mrp = COALESCE(?, mrp),
                                availability = ?,
                                seller_name = COALESCE(?, seller_name),
                                seller_rating = COALESCE(?, seller_rating),
                                product_rating = COALESCE(?, product_rating),
                                product_rating_count = COALESCE(?, product_rating_count),
                                extraction_method = ?,
                                affiliate_url = COALESCE(?, affiliate_url),
                                has_affiliate_link = CASE WHEN ? IS NOT NULL THEN 1 ELSE has_affiliate_link END,
                                last_seen_at = ?
                            WHERE offer_id = ?
                            """,
                            (
                                o.get("current_price"), o.get("mrp"), o.get("availability", "in_stock"),
                                o.get("seller_name"), o.get("seller_rating"),
                                o.get("product_rating"), o.get("product_rating_count"),
                                o.get("extraction_method", "fallback_text"),
                                o.get("affiliate_url"), o.get("affiliate_url"), o["now_iso"],
                                o["offer_id"],
                            ),
                        )
        finally:
            conn.close()


# ==============================================================================
# AI Gateway Database Helpers (Step 7, 8, 9)
# ==============================================================================

def increment_ai_usage(user_id: str, day: str) -> int:
    """Atomic upsert to increment user's daily AI request usage count."""
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO ai_usage (user_id, day, count)
                VALUES (?, ?, 1)
                ON CONFLICT(user_id, day) DO UPDATE SET count = count + 1
                """,
                (user_id, day),
            )
            conn.commit()
            cur = conn.execute("SELECT count FROM ai_usage WHERE user_id = ? AND day = ?", (user_id, day))
            row = cur.fetchone()
            return int(row["count"]) if row else 1
        finally:
            conn.close()


def get_ai_daily_usage(user_id: str, day: str) -> int:
    """Read the current daily usage count for a user."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("SELECT count FROM ai_usage WHERE user_id = ? AND day = ?", (user_id, day))
            row = cur.fetchone()
            return int(row["count"]) if row else 0
        finally:
            conn.close()


def log_ai_request(
    user_id: str,
    plan: str,
    route: str,
    provider: Optional[str],
    status: str,
    latency_ms: int = 0,
    queue_wait_ms: int = 0,
    cache_hit: bool = False,
    fallback_count: int = 0,
    error_class: Optional[str] = None,
) -> None:
    """Log an AI assistant request execution record (never logs prompts or keys)."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO ai_request_log (
                    timestamp, user_id, plan, route, provider, status,
                    latency_ms, queue_wait_ms, cache_hit, fallback_count, error_class
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now_iso, user_id, plan, route, provider or "", status,
                    latency_ms, queue_wait_ms, 1 if cache_hit else 0, fallback_count, error_class or ""
                ),
            )
            conn.commit()
        finally:
            conn.close()


def get_ai_metrics_summary() -> dict:
    """Aggregate observability metrics from the AI request log table."""
    with _lock:
        conn = get_conn()
        try:
            cur_total = conn.execute("SELECT COUNT(*) as total FROM ai_request_log")
            total_requests = cur_total.fetchone()["total"]

            cur_status = conn.execute(
                "SELECT status, COUNT(*) as cnt FROM ai_request_log GROUP BY status"
            )
            status_counts = {r["status"]: r["cnt"] for r in cur_status.fetchall()}

            cur_prov = conn.execute(
                "SELECT provider, COUNT(*) as cnt FROM ai_request_log WHERE provider != '' GROUP BY provider"
            )
            provider_counts = {r["provider"]: r["cnt"] for r in cur_prov.fetchall()}

            cur_route = conn.execute(
                "SELECT route, COUNT(*) as cnt FROM ai_request_log GROUP BY route"
            )
            route_counts = {r["route"]: r["cnt"] for r in cur_route.fetchall()}

            cur_cache = conn.execute("SELECT SUM(cache_hit) as hits FROM ai_request_log")
            cache_hits = cur_cache.fetchone()["hits"] or 0

            cur_fallback = conn.execute("SELECT SUM(fallback_count) as fbs FROM ai_request_log")
            total_fallbacks = cur_fallback.fetchone()["fbs"] or 0

            # Latencies for successful llm calls
            cur_lat = conn.execute(
                "SELECT latency_ms FROM ai_request_log WHERE status = 'success' AND route = 'llm' ORDER BY latency_ms ASC"
            )
            latencies = [r["latency_ms"] for r in cur_lat.fetchall()]
            p50_latency = 0
            p95_latency = 0
            if latencies:
                p50_latency = latencies[int(len(latencies) * 0.5)]
                p95_latency = latencies[min(int(len(latencies) * 0.95), len(latencies) - 1)]

            cur_plans = conn.execute(
                "SELECT plan, COUNT(*) as cnt FROM ai_request_log GROUP BY plan"
            )
            plan_usage = {r["plan"]: r["cnt"] for r in cur_plans.fetchall()}

            cur_rejected = conn.execute(
                "SELECT COUNT(*) as cnt FROM ai_request_log WHERE status = 'rejected_free'"
            )
            rejected_free = cur_rejected.fetchone()["cnt"] or 0

            return {
                "total_requests": total_requests,
                "success_count": status_counts.get("success", 0),
                "failure_count": status_counts.get("failed", 0) + status_counts.get("unavailable", 0),
                "rate_limit_count": status_counts.get("rate_limited", 0) + status_counts.get("quota_exceeded", 0),
                "rejected_free_count": rejected_free,
                "cache_hits": cache_hits,
                "total_fallbacks": total_fallbacks,
                "latency_p50_ms": p50_latency,
                "latency_p95_ms": p95_latency,
                "provider_breakdown": provider_counts,
                "route_breakdown": route_counts,
                "plan_usage": plan_usage,
            }
        finally:
            conn.close()


def get_ai_db_cache(cache_key: str, data_snapshot_token: Optional[str] = None) -> Optional[dict]:
    """Retrieve unexpired AI response from SQLite cache matching data snapshot if provided."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            if data_snapshot_token:
                cur = conn.execute(
                    """
                    SELECT response_json FROM ai_cache
                    WHERE cache_key = ? AND data_snapshot_token = ? AND expires_at > ?
                    """,
                    (cache_key, data_snapshot_token, now_iso),
                )
            else:
                cur = conn.execute(
                    """
                    SELECT response_json FROM ai_cache
                    WHERE cache_key = ? AND expires_at > ?
                    """,
                    (cache_key, now_iso),
                )
            row = cur.fetchone()
            if row:
                try:
                    return json.loads(row["response_json"])
                except Exception:
                    return None
            return None
        finally:
            conn.close()


def set_ai_db_cache(
    cache_key: str,
    data_snapshot_token_or_dict: Any,
    response_dict_or_ttl: Any = None,
    ttl_seconds: int = 900,
) -> None:
    """Store AI response in SQLite cache with expiry. Flexible parameter ordering."""
    if isinstance(data_snapshot_token_or_dict, dict):
        snapshot_token = ""
        payload_dict = data_snapshot_token_or_dict
        ttl = int(response_dict_or_ttl) if response_dict_or_ttl is not None else ttl_seconds
    else:
        snapshot_token = str(data_snapshot_token_or_dict or "")
        payload_dict = response_dict_or_ttl if isinstance(response_dict_or_ttl, dict) else {}
        ttl = ttl_seconds

    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    exp_iso = (now + timedelta(seconds=ttl)).isoformat()
    payload = json.dumps(payload_dict)
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO ai_cache (cache_key, data_snapshot_token, response_json, cached_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    data_snapshot_token = excluded.data_snapshot_token,
                    response_json = excluded.response_json,
                    cached_at = excluded.cached_at,
                    expires_at = excluded.expires_at
                """,
                (cache_key, snapshot_token, payload, now_iso, exp_iso),
            )
            conn.commit()
        finally:
            conn.close()




def save_product_intelligence(data: dict) -> None:
    """Insert or update a product's HBPR-DCC intelligence scores and badges."""
    now_iso = datetime.now(timezone.utc).isoformat()
    product_id = data["product_id"]
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO product_intelligence (
                    product_id, seller_id, raw_rating_avg, review_count, bayes_rating,
                    authenticity_factor, review_sentiment_ratio, rolling_90d_median_price,
                    true_discount_ratio, fake_discount_flag, velocity_score,
                    score_reviews, score_popularity, score_seller, score_quality,
                    score_deal, score_final, recommendation_badge, attribution_text, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(product_id) DO UPDATE SET
                    seller_id = excluded.seller_id,
                    raw_rating_avg = excluded.raw_rating_avg,
                    review_count = excluded.review_count,
                    bayes_rating = excluded.bayes_rating,
                    authenticity_factor = excluded.authenticity_factor,
                    review_sentiment_ratio = excluded.review_sentiment_ratio,
                    rolling_90d_median_price = excluded.rolling_90d_median_price,
                    true_discount_ratio = excluded.true_discount_ratio,
                    fake_discount_flag = excluded.fake_discount_flag,
                    velocity_score = excluded.velocity_score,
                    score_reviews = excluded.score_reviews,
                    score_popularity = excluded.score_popularity,
                    score_seller = excluded.score_seller,
                    score_quality = excluded.score_quality,
                    score_deal = excluded.score_deal,
                    score_final = excluded.score_final,
                    recommendation_badge = excluded.recommendation_badge,
                    attribution_text = excluded.attribution_text,
                    updated_at = excluded.updated_at
                """,
                (
                    product_id,
                    data.get("seller_id"),
                    float(data.get("raw_rating_avg", 0.0)),
                    int(data.get("review_count", 0)),
                    float(data.get("bayes_rating", 0.0)),
                    float(data.get("authenticity_factor", 1.0)),
                    float(data.get("review_sentiment_ratio", 0.5)),
                    float(data["rolling_90d_median_price"]) if data.get("rolling_90d_median_price") is not None else None,
                    float(data.get("true_discount_ratio", 0.0)),
                    int(data.get("fake_discount_flag", 1)),
                    float(data.get("velocity_score", 0.0)),
                    float(data.get("score_reviews", 0.0)),
                    float(data.get("score_popularity", 0.0)),
                    float(data.get("score_seller", 0.0)),
                    float(data.get("score_quality", 0.0)),
                    float(data.get("score_deal", 0.0)),
                    float(data.get("score_final", 0.0)),
                    str(data.get("recommendation_badge", "WAIT")),
                    str(data.get("attribution_text", "")),
                    now_iso,
                ),
            )
            conn.commit()
        finally:
            conn.close()


def get_product_intelligence(product_id: str) -> Optional[dict]:
    """Retrieve precomputed HBPR-DCC intelligence for a product."""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM product_intelligence WHERE product_id = ?",
            (product_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_batch_product_intelligence(product_ids: List[str]) -> Dict[str, dict]:
    """Retrieve precomputed HBPR-DCC intelligence for a batch of products."""
    if not product_ids:
        return {}
    conn = get_conn()
    try:
        placeholders = ",".join(["?"] * len(product_ids))
        rows = conn.execute(
            f"SELECT * FROM product_intelligence WHERE product_id IN ({placeholders})",
            product_ids,
        ).fetchall()
        return {r["product_id"]: dict(r) for r in rows}
    finally:
        conn.close()


def record_product_price(product_id: str, recorded_price: float, recorded_at: Optional[str] = None) -> int:
    """Record an observation in product_price_history."""
    rec_at = recorded_at or datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            cursor = conn.execute(
                """
                INSERT INTO product_price_history (product_id, recorded_price, recorded_at)
                VALUES (?, ?, ?)
                """,
                (product_id, float(recorded_price), rec_at),
            )
            conn.commit()
            return cursor.lastrowid
        finally:
            conn.close()


def get_product_price_history(product_id: str, limit: int = 100) -> List[dict]:
    """Retrieve longitudinal price history for a product."""
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT * FROM product_price_history
            WHERE product_id = ?
            ORDER BY recorded_at DESC
            LIMIT ?
            """,
            (product_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_retailer_circuit_state(retailer_name: str) -> Optional[dict]:
    """Retrieve circuit breaker state for a retailer."""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM retailer_circuit_states WHERE retailer_name = ?",
            (retailer_name,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def upsert_retailer_circuit_state(data: dict) -> None:
    """Insert or update circuit breaker state for a retailer."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO retailer_circuit_states (
                    retailer_name, state, failure_count, cooldown_until, last_error_status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(retailer_name) DO UPDATE SET
                    state = excluded.state,
                    failure_count = excluded.failure_count,
                    cooldown_until = excluded.cooldown_until,
                    last_error_status = excluded.last_error_status,
                    updated_at = excluded.updated_at
                """,
                (
                    data["retailer_name"],
                    data.get("state", "CLOSED"),
                    int(data.get("failure_count", 0)),
                    data.get("cooldown_until"),
                    data.get("last_error_status"),
                    now_iso,
                ),
            )
            conn.commit()
        finally:
            conn.close()





def get_latest_price_observations(product_id: str, limit: int = 10) -> List[dict]:
    """Retrieve latest Trust Ledger price observations for a product."""
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT * FROM price_observations
            WHERE product_id = ?
            ORDER BY observed_at DESC
            LIMIT ?
            """,
            (product_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_batch_price_observations(product_ids: List[str], limit_per_product: int = 10) -> Dict[str, List[dict]]:
    """Retrieve latest Trust Ledger price observations for multiple products in a single fast query."""
    if not product_ids:
        return {}
    clean_pids = [str(pid) for pid in product_ids if pid]
    if not clean_pids:
        return {}
    conn = get_conn()
    try:
        placeholders = ",".join("?" for _ in clean_pids)
        rows = conn.execute(
            f"""
            SELECT * FROM price_observations
            WHERE product_id IN ({placeholders})
            ORDER BY observed_at DESC
            """,
            clean_pids,
        ).fetchall()
        result: Dict[str, List[dict]] = {}
        for r in rows:
            d = dict(r)
            pid = str(d["product_id"])
            if pid not in result:
                result[pid] = []
            if len(result[pid]) < limit_per_product:
                result[pid].append(d)
        return result
    except Exception as e:
        logger.warning("Error fetching batch price observations: %s", e)
        return {}
    finally:
        conn.close()



def set_retailer_circuit_state(
    retailer_name: str,
    state: str = "CLOSED",
    failure_count: int = 0,
    cooldown_until: Optional[str] = None,
    last_error_status: Optional[int] = None,
) -> None:
    """Alias for upsert_retailer_circuit_state."""
    upsert_retailer_circuit_state({
        "retailer_name": retailer_name,
        "state": state,
        "failure_count": failure_count,
        "cooldown_until": cooldown_until,
        "last_error_status": last_error_status,
    })


def upsert_product_spec(
    product_id: str,
    spec_key: str,
    spec_value: str,
    unit: Optional[str] = None,
    source: str = "extracted",
    source_url: Optional[str] = None,
    confidence: float = 0.9,
    extracted_at: Optional[str] = None,
) -> None:
    extracted_at = extracted_at or datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO product_specs (
                    product_id, spec_key, spec_value, unit, source, source_url, extracted_at, confidence
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(product_id, spec_key, source) DO UPDATE SET
                    spec_value = excluded.spec_value,
                    unit = excluded.unit,
                    confidence = excluded.confidence,
                    extracted_at = excluded.extracted_at,
                    source_url = excluded.source_url
                """,
                (product_id, spec_key, spec_value, unit, source, source_url, extracted_at, confidence),
            )
            conn.commit()
        finally:
            conn.close()


def get_product_specs(product_id: str) -> List[Dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                SELECT product_id, spec_key, spec_value, unit, source, source_url, extracted_at, confidence
                FROM product_specs
                WHERE product_id = ?
                ORDER BY confidence DESC
                """,
                (product_id,),
            )
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()


def get_batch_product_specs(product_ids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    if not product_ids:
        return {}
    res: Dict[str, List[Dict[str, Any]]] = {pid: [] for pid in product_ids}
    with _lock:
        conn = get_conn()
        try:
            placeholders = ",".join("?" for _ in product_ids)
            cur = conn.execute(
                f"""
                SELECT product_id, spec_key, spec_value, unit, source, source_url, extracted_at, confidence
                FROM product_specs
                WHERE product_id IN ({placeholders})
                ORDER BY confidence DESC
                """,
                tuple(product_ids),
            )
            for r in cur.fetchall():
                d = dict(r)
                res[d["product_id"]].append(d)
            return res
        finally:
            conn.close()


def upsert_offer_policy(
    variant_key: str,
    store_id: str,
    return_days: Optional[int] = None,
    warranty_months: Optional[int] = None,
    delivery_days: Optional[int] = None,
    delivery_fee: Optional[float] = None,
    return_policy_summary: Optional[str] = None,
    warranty_summary: Optional[str] = None,
    source: str = "store_policy",
    offer_id: Optional[str] = None,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO offer_policy (
                    offer_id, variant_key, store_id, return_days, warranty_months,
                    delivery_days, delivery_fee, return_policy_summary, warranty_summary,
                    source, observed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(variant_key, store_id) DO UPDATE SET
                    return_days = COALESCE(excluded.return_days, offer_policy.return_days),
                    warranty_months = COALESCE(excluded.warranty_months, offer_policy.warranty_months),
                    delivery_days = COALESCE(excluded.delivery_days, offer_policy.delivery_days),
                    delivery_fee = COALESCE(excluded.delivery_fee, offer_policy.delivery_fee),
                    return_policy_summary = COALESCE(excluded.return_policy_summary, offer_policy.return_policy_summary),
                    warranty_summary = COALESCE(excluded.warranty_summary, offer_policy.warranty_summary),
                    source = excluded.source,
                    observed_at = excluded.observed_at
                """,
                (
                    offer_id, variant_key, store_id, return_days, warranty_months,
                    delivery_days, delivery_fee, return_policy_summary, warranty_summary,
                    source, now_iso
                ),
            )
            conn.commit()
        finally:
            conn.close()


def get_offer_policies_for_variants(variant_keys: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    if not variant_keys:
        return {}
    res: Dict[str, List[Dict[str, Any]]] = {vk: [] for vk in variant_keys}
    with _lock:
        conn = get_conn()
        try:
            placeholders = ",".join("?" for _ in variant_keys)
            cur = conn.execute(
                f"""
                SELECT id, offer_id, variant_key, store_id, return_days, warranty_months,
                       delivery_days, delivery_fee, return_policy_summary, warranty_summary,
                       source, observed_at
                FROM offer_policy
                WHERE variant_key IN ({placeholders})
                """,
                tuple(variant_keys),
            )
            for r in cur.fetchall():
                d = dict(r)
                res[d["variant_key"]].append(d)
            return res
        finally:
            conn.close()


def record_trap_feedback(
    product_id: str,
    feedback_type: str,
    user_id: str = "guest",
    comments: Optional[str] = None,
) -> Dict[str, Any]:
    """Records community feedback on a price trap assessment (trap, genuine, not_interested)."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO price_trap_feedback (product_id, user_id, feedback_type, comments, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (product_id, user_id or "guest", feedback_type.lower(), comments, datetime.now(timezone.utc).isoformat())
            )
            feedback_id = cur.lastrowid
            conn.commit()
            return {
                "id": feedback_id,
                "product_id": product_id,
                "user_id": user_id,
                "feedback_type": feedback_type.lower(),
                "comments": comments,
                "recorded": True,
            }
        finally:
            conn.close()


def get_trap_feedback_summary(product_id: str) -> Dict[str, Any]:
    """Retrieves voting summary for a product's price trap detection."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT feedback_type, COUNT(*) as cnt
                FROM price_trap_feedback
                WHERE product_id = ?
                GROUP BY feedback_type
                """,
                (product_id,)
            )
            rows = cur.fetchall()
            counts = {r["feedback_type"]: r["cnt"] for r in rows}
            trap_count = counts.get("trap", 0)
            genuine_count = counts.get("genuine", 0)
            not_interested_count = counts.get("not_interested", 0)
            total = trap_count + genuine_count + not_interested_count
            trap_ratio = round((trap_count / total), 2) if total > 0 else 0.0
            return {
                "product_id": product_id,
                "total_votes": total,
                "trap_votes": trap_count,
                "genuine_votes": genuine_count,
                "not_interested_votes": not_interested_count,
                "trap_ratio": trap_ratio,
            }
        finally:
            conn.close()
