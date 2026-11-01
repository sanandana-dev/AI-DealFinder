-- 0001_initial_schema.down.sql
-- Down-script dropping only NEW tables introduced by 0001_initial_schema.sql.
-- For table schema alterations (columns/indexes), rollback = restore the automatic SQLite backup.

DROP TABLE IF EXISTS cart_plans;
DROP TABLE IF EXISTS rate_limits;
DROP TABLE IF EXISTS notifications;
DROP TABLE IF EXISTS watchlist_items;
DROP TABLE IF EXISTS saved_products;
DROP TABLE IF EXISTS shopping_profiles;

DELETE FROM schema_migrations WHERE version = '0001_initial_schema';
