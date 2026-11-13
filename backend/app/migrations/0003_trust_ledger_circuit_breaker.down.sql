-- 0003_trust_ledger_circuit_breaker.down.sql
-- Rollback for Trust Ledger & Circuit Breaker migration

DROP TABLE IF EXISTS price_observations;
DROP TABLE IF EXISTS retailer_circuit_states;
DROP INDEX IF EXISTS idx_products_gtin;
DROP INDEX IF EXISTS idx_products_canonical_title;
DROP INDEX IF EXISTS idx_products_model_number;

