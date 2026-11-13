-- 0004_hbpr_product_intelligence.sql
-- Additive migration for Hybrid Bayesian-Anchored Parametric Ranking with Dynamic Contextual Calibration (HBPR-DCC)

-- 1. Ensure columns exist on sellers table
ALTER TABLE sellers ADD COLUMN platform_seller_id TEXT;
ALTER TABLE sellers ADD COLUMN seller_name TEXT;
ALTER TABLE sellers ADD COLUMN verification_tier TEXT DEFAULT 'UNVERIFIED';
ALTER TABLE sellers ADD COLUMN positive_feedback_count INTEGER DEFAULT 0;
ALTER TABLE sellers ADD COLUMN negative_feedback_count INTEGER DEFAULT 0;
ALTER TABLE sellers ADD COLUMN fulfillment_rate REAL DEFAULT 98.00;
ALTER TABLE sellers ADD COLUMN cancellation_rate REAL DEFAULT 0.00;
ALTER TABLE sellers ADD COLUMN updated_at TEXT;

UPDATE sellers SET seller_name = name WHERE seller_name IS NULL AND name IS NOT NULL;
UPDATE sellers SET platform_seller_id = external_seller_id WHERE platform_seller_id IS NULL AND external_seller_id IS NOT NULL;

-- 2. Ensure brand_tier and specifications exist on products table
ALTER TABLE products ADD COLUMN brand_tier TEXT DEFAULT 'TIER_3';
ALTER TABLE products ADD COLUMN specifications TEXT DEFAULT '{}';

-- 3. Product Price History tracking table
CREATE TABLE IF NOT EXISTS product_price_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id TEXT NOT NULL,
    recorded_price REAL NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
);

CREATE INDEX IF NOT EXISTS idx_price_history_lookup ON product_price_history(product_id, recorded_at DESC);

-- 4. Aggregated Product Analytics Table (product_intelligence)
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

