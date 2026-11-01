-- 0001_initial_schema.sql
-- Additive migration for DealFinder ULTRA personal shopping assistant architecture.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);

-- User accounts and authentication
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    tier TEXT DEFAULT 'free',
    plan TEXT DEFAULT 'FREE',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

CREATE TABLE IF NOT EXISTS subscriptions (
    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    plan TEXT NOT NULL DEFAULT 'FREE' CHECK (plan IN ('FREE', 'PRO', 'ULTRA')),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'canceled', 'past_due', 'expired')),
    current_period_end TEXT,
    provider_ref TEXT,
    updated_at TEXT NOT NULL
);

-- Shopping profiles with JSON validation
CREATE TABLE IF NOT EXISTS shopping_profiles (
    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    profile_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(profile_json)),
    personalization_enabled INTEGER NOT NULL DEFAULT 1,
    version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);


-- Saved items
CREATE TABLE IF NOT EXISTS saved_products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    product_id TEXT NOT NULL,
    variant_key TEXT,
    saved_at TEXT NOT NULL,
    UNIQUE(user_id, product_id)
);

-- Watchlist items with integer paise target prices
CREATE TABLE IF NOT EXISTS watchlist_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    product_id TEXT NOT NULL,
    variant_key TEXT,
    target_price_paise INTEGER NOT NULL CHECK (target_price_paise > 0),
    active INTEGER NOT NULL DEFAULT 1,
    last_notified_price_paise INTEGER,
    last_notified_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, product_id)
);
CREATE INDEX IF NOT EXISTS idx_watchlist_items_active_product ON watchlist_items(product_id) WHERE active=1;

-- Deduplicated notifications
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    dedupe_key TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    payload_json TEXT,
    read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, dedupe_key)
);

-- Investigation records
CREATE TABLE IF NOT EXISTS investigations (
    investigation_id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(user_id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    canonical_url TEXT,
    status TEXT NOT NULL,
    result_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Cart planning state
CREATE TABLE IF NOT EXISTS cart_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    name TEXT,
    budget_paise INTEGER,
    strategy TEXT,
    plan_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);


-- Fixed-window rate limiting buckets
CREATE TABLE IF NOT EXISTS rate_limits (
    bucket TEXT NOT NULL,
    window_start INTEGER NOT NULL,
    count INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (bucket, window_start)
);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_price_history_variant_store_obs ON price_history(variant_key, store_id, observed_at);

-- De-duplicate existing deals safely keeping the newest row, then enforce UNIQUE
DELETE FROM deals
WHERE id NOT IN (
    SELECT MAX(id)
    FROM deals
    GROUP BY variant_key, store_id
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_deals_variant_store ON deals(variant_key, store_id);
