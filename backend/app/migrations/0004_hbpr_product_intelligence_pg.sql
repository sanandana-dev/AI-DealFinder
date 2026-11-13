-- 0004_hbpr_product_intelligence_pg.sql
-- PostgreSQL Idempotent Migration: Hybrid Bayesian-Anchored Parametric Ranking with Dynamic Contextual Calibration (HBPR-DCC)

-- 1. Sellers Table Enhancements
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS platform_seller_id VARCHAR(128);
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS seller_name VARCHAR(255);
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS verification_tier VARCHAR(32) DEFAULT 'UNVERIFIED';
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS positive_feedback_count INT DEFAULT 0;
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS negative_feedback_count INT DEFAULT 0;
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS fulfillment_rate NUMERIC(5,2) DEFAULT 98.00;
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS cancellation_rate NUMERIC(5,2) DEFAULT 0.00;
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW();

-- 2. Products Table Enhancements
ALTER TABLE products ADD COLUMN IF NOT EXISTS brand_tier VARCHAR(16) DEFAULT 'TIER_3';
ALTER TABLE products ADD COLUMN IF NOT EXISTS specifications JSONB DEFAULT '{}'::jsonb;

-- 3. Product Price History Tracking Table
CREATE TABLE IF NOT EXISTS product_price_history (
    id BIGSERIAL PRIMARY KEY,
    product_id VARCHAR(128) NOT NULL,
    recorded_price NUMERIC(10,2) NOT NULL,
    recorded_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_price_history_lookup ON product_price_history(product_id, recorded_at DESC);

-- 4. Aggregated Product Analytics Table (Precomputed by Offline Worker / Analytical Engine)
CREATE TABLE IF NOT EXISTS product_intelligence (
    product_id VARCHAR(128) PRIMARY KEY,
    seller_id VARCHAR(128),
    raw_rating_avg NUMERIC(3,2) DEFAULT 0.00,
    review_count INT DEFAULT 0,
    bayes_rating NUMERIC(4,3) DEFAULT 0.000,
    authenticity_factor NUMERIC(3,2) DEFAULT 1.00,
    review_sentiment_ratio NUMERIC(3,2) DEFAULT 0.50,
    rolling_90d_median_price NUMERIC(10,2),
    true_discount_ratio NUMERIC(4,3) DEFAULT 0.000,
    fake_discount_flag SMALLINT DEFAULT 1, -- 1: Normal, 0: Fake Hike Detected
    velocity_score NUMERIC(4,3) DEFAULT 0.000,
    score_reviews NUMERIC(4,3) DEFAULT 0.000,
    score_popularity NUMERIC(4,3) DEFAULT 0.000,
    score_seller NUMERIC(4,3) DEFAULT 0.000,
    score_quality NUMERIC(4,3) DEFAULT 0.000,
    score_deal NUMERIC(4,3) DEFAULT 0.000,
    score_final NUMERIC(4,3) DEFAULT 0.000,
    recommendation_badge VARCHAR(16) DEFAULT 'WAIT',
    attribution_text TEXT,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_intel_composite ON product_intelligence(product_id, recommendation_badge);
CREATE INDEX IF NOT EXISTS idx_intel_score_final ON product_intelligence(score_final DESC);

