-- 0004_hbpr_product_intelligence.down.sql
-- Rollback for HBPR Product Intelligence migration

DROP TABLE IF EXISTS product_intelligence;
DROP TABLE IF EXISTS product_price_history;
DROP INDEX IF EXISTS idx_intel_composite;
DROP INDEX IF EXISTS idx_intel_score_final;
DROP INDEX IF EXISTS idx_price_history_lookup;

