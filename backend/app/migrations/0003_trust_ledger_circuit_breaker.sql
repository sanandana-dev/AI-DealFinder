-- 0003_trust_ledger_circuit_breaker.sql
-- Non-destructive additive migration: Trust Ledger & Resilient Circuit Breaker

-- 1. Ensure columns gtin, mpn exist on products table
ALTER TABLE products ADD COLUMN gtin TEXT;
ALTER TABLE products ADD COLUMN mpn TEXT;

UPDATE products SET gtin = gtin_ean WHERE gtin IS NULL AND gtin_ean IS NOT NULL;

-- 2. Indexes on products for catalog lookup
CREATE INDEX IF NOT EXISTS idx_products_gtin ON products(gtin);
CREATE INDEX IF NOT EXISTS idx_products_canonical_title ON products(canonical_title);
CREATE INDEX IF NOT EXISTS idx_products_model_number ON products(model_number);
CREATE INDEX IF NOT EXISTS idx_products_mpn ON products(mpn);

-- 3. Trust Ledger: price_observations Table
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

-- 4. Circuit Breaker States: retailer_circuit_states Table
CREATE TABLE IF NOT EXISTS retailer_circuit_states (
    retailer_name VARCHAR(50) PRIMARY KEY,
    state VARCHAR(20) DEFAULT 'CLOSED',
    failure_count INT DEFAULT 0,
    cooldown_until TEXT,
    last_error_status INT,
    updated_at TEXT DEFAULT (CURRENT_TIMESTAMP)
);

-- Seed initial circuit breaker states for core retailers
INSERT OR IGNORE INTO retailer_circuit_states (retailer_name, state, failure_count, cooldown_until, last_error_status, updated_at)
VALUES
    ('Amazon', 'CLOSED', 0, NULL, NULL, CURRENT_TIMESTAMP),
    ('Flipkart', 'CLOSED', 0, NULL, NULL, CURRENT_TIMESTAMP),
    ('Croma', 'CLOSED', 0, NULL, NULL, CURRENT_TIMESTAMP),
    ('Tata CLiQ', 'CLOSED', 0, NULL, NULL, CURRENT_TIMESTAMP),
    ('AJIO', 'CLOSED', 0, NULL, NULL, CURRENT_TIMESTAMP),
    ('Reliance Digital', 'CLOSED', 0, NULL, NULL, CURRENT_TIMESTAMP),
    ('Snapdeal', 'CLOSED', 0, NULL, NULL, CURRENT_TIMESTAMP);
