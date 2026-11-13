-- 0002_price_trap_detector.sql
-- Additive migration for Price Trap Detector & Historical Price Intelligence System.

-- 1. Marketplaces Table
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

-- Seed core supported marketplaces
INSERT OR IGNORE INTO marketplaces (slug, name, base_url, country_code, default_currency, is_active, created_at)
VALUES 
    ('amazon-in', 'Amazon India', 'https://www.amazon.in', 'IN', 'INR', 1, CURRENT_TIMESTAMP),
    ('flipkart', 'Flipkart', 'https://www.flipkart.com', 'IN', 'INR', 1, CURRENT_TIMESTAMP),
    ('croma', 'Croma', 'https://www.croma.com', 'IN', 'INR', 1, CURRENT_TIMESTAMP),
    ('tatacliq', 'Tata CLiQ', 'https://www.tatacliq.com', 'IN', 'INR', 1, CURRENT_TIMESTAMP),
    ('pricelists-global', 'Pricelists.org', 'https://pricelists.org', 'GLOBAL', 'INR', 1, CURRENT_TIMESTAMP);

-- 2. Sellers Table
CREATE TABLE IF NOT EXISTS sellers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    marketplace_id INTEGER NOT NULL REFERENCES marketplaces(id) ON DELETE CASCADE,
    external_seller_id TEXT,
    name TEXT NOT NULL,
    rating REAL,
    is_official_brand_store INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE (marketplace_id, name)
);

-- 3. Product Marketplace Listings (`product_prices` / Current Offer State)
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

-- 4. Discount Events Table (`discount_events`)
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

-- 5. Price Detection Results Table (`price_detection_results` - Read Model)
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

-- 6. Dataset Imports Audit Table (`dataset_imports`)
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

-- Indexes for Price Trap Detector
CREATE INDEX IF NOT EXISTS idx_product_prices_product ON product_prices (product_id);
CREATE INDEX IF NOT EXISTS idx_product_prices_marketplace ON product_prices (marketplace_id, external_id);
CREATE INDEX IF NOT EXISTS idx_discount_events_price ON discount_events (product_price_id, detected_at DESC);
CREATE INDEX IF NOT EXISTS idx_detection_score ON price_detection_results (deal_classification, deal_score DESC);
CREATE INDEX IF NOT EXISTS idx_detection_product ON price_detection_results (product_id);
CREATE INDEX IF NOT EXISTS idx_dataset_imports_status ON dataset_imports (status, started_at DESC);

