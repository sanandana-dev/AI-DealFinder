-- 0003_trust_ledger_circuit_breaker_pg.sql
-- PostgreSQL Non-destructive idempotent migration: Trust Ledger & Resilient Circuit Breaker

-- 1. Enable pg_trgm extension for GIN trigram indexing
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 2. Ensure columns exist on products
ALTER TABLE products ADD COLUMN IF NOT EXISTS gtin VARCHAR;
ALTER TABLE products ADD COLUMN IF NOT EXISTS brand VARCHAR;
ALTER TABLE products ADD COLUMN IF NOT EXISTS model_number VARCHAR;
ALTER TABLE products ADD COLUMN IF NOT EXISTS mpn VARCHAR;

-- Trigram GIN index for full-text / fuzzy search on products
CREATE INDEX IF NOT EXISTS idx_products_title_trgm ON products USING gin (canonical_title gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_products_gtin ON products (gtin);
CREATE INDEX IF NOT EXISTS idx_products_mpn ON products (mpn);

-- 3. Trust Ledger: price_observations Table
CREATE TABLE IF NOT EXISTS price_observations (
    id BIGSERIAL PRIMARY KEY,
    product_id BIGINT REFERENCES products(id) ON DELETE CASCADE,
    retailer_name VARCHAR(50) NOT NULL,
    price NUMERIC(12, 2) NOT NULL,
    currency VARCHAR(3) DEFAULT 'INR',
    in_stock BOOLEAN DEFAULT TRUE,
    source_type VARCHAR(30) NOT NULL, -- 'AFFILIATE_FEED', 'API', 'SCHEDULED_OBSERVATION'
    verification_status VARCHAR(30) NOT NULL, -- 'LIVE_VERIFIED', 'CACHED', 'STALE', 'RATE_LIMITED', 'UNAVAILABLE', 'NOT_CHECKED'
    observed_at TIMESTAMPTZ DEFAULT NOW() NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_obs_product_retailer ON price_observations (product_id, retailer_name, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_obs_observed_at ON price_observations (observed_at DESC);

-- 4. Circuit Breaker States: retailer_circuit_states Table
CREATE TABLE IF NOT EXISTS retailer_circuit_states (
    retailer_name VARCHAR(50) PRIMARY KEY,
    state VARCHAR(20) DEFAULT 'CLOSED', -- 'CLOSED', 'OPEN', 'HALF_OPEN'
    failure_count INT DEFAULT 0,
    cooldown_until TIMESTAMPTZ,
    last_error_status INT,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Seed initial circuit breaker states for core retailers
INSERT INTO retailer_circuit_states (retailer_name, state, failure_count, cooldown_until, last_error_status, updated_at)
VALUES
    ('Amazon', 'CLOSED', 0, NULL, NULL, NOW()),
    ('Flipkart', 'CLOSED', 0, NULL, NULL, NOW()),
    ('Croma', 'CLOSED', 0, NULL, NULL, NOW()),
    ('Tata CLiQ', 'CLOSED', 0, NULL, NULL, NOW()),
    ('AJIO', 'CLOSED', 0, NULL, NULL, NOW()),
    ('Reliance Digital', 'CLOSED', 0, NULL, NULL, NOW()),
    ('Snapdeal', 'CLOSED', 0, NULL, NULL, NOW())
ON CONFLICT (retailer_name) DO NOTHING;

