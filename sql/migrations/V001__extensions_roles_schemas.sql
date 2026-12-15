-- =============================================================================
-- V001 - Extensions, group roles and the five warehouse layers (schemas)
-- =============================================================================
-- Group roles are NOLOGIN; login users (from environment variables) are granted
-- membership by `datapulse db init`. Privileges are always granted to groups.

CREATE EXTENSION IF NOT EXISTS btree_gist;   -- needed for SCD2 exclusion constraints

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dp_etl_writer') THEN
        CREATE ROLE dp_etl_writer NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dp_analytics_reader') THEN
        CREATE ROLE dp_analytics_reader NOLOGIN;
    END IF;
END
$$;

CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS warehouse;
CREATE SCHEMA IF NOT EXISTS marts;
CREATE SCHEMA IF NOT EXISTS ops;

COMMENT ON SCHEMA raw       IS 'Landing zone: source CSV rows stored verbatim as text plus ingestion metadata.';
COMMENT ON SCHEMA staging   IS 'Cleaned, typed, validated and de-duplicated latest state of every source entity.';
COMMENT ON SCHEMA warehouse IS 'Star schema: conformed dimensions (SCD1/SCD2) and fact_sales at order-item grain.';
COMMENT ON SCHEMA marts     IS 'Business-facing views, materialized views and metric functions. The only schema the dashboard reads.';
COMMENT ON SCHEMA ops       IS 'Pipeline metadata: batch manifests, run logs, rejected records, data-quality results.';

-- Nobody but the owner may create objects in public.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- ---------------------------------------------------------------- schema usage
GRANT USAGE ON SCHEMA raw, staging, warehouse, marts, ops TO dp_etl_writer;
GRANT USAGE ON SCHEMA marts TO dp_analytics_reader;

-- ---------------------------------------------- default privileges (future objects)
-- Functions are executable by PUBLIC by default: revoke that globally for this owner.
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

ALTER DEFAULT PRIVILEGES IN SCHEMA raw, staging
    GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON TABLES TO dp_etl_writer;
-- Warehouse is append/update only for the loader: no DELETE, no TRUNCATE.
ALTER DEFAULT PRIVILEGES IN SCHEMA warehouse
    GRANT SELECT, INSERT, UPDATE ON TABLES TO dp_etl_writer;
ALTER DEFAULT PRIVILEGES IN SCHEMA ops
    GRANT SELECT, INSERT, UPDATE ON TABLES TO dp_etl_writer;
ALTER DEFAULT PRIVILEGES IN SCHEMA marts
    GRANT SELECT ON TABLES TO dp_etl_writer, dp_analytics_reader;

ALTER DEFAULT PRIVILEGES IN SCHEMA raw, staging, warehouse, ops
    GRANT USAGE, SELECT ON SEQUENCES TO dp_etl_writer;

ALTER DEFAULT PRIVILEGES IN SCHEMA raw, staging, warehouse, ops, marts
    GRANT EXECUTE ON FUNCTIONS TO dp_etl_writer;
ALTER DEFAULT PRIVILEGES IN SCHEMA marts
    GRANT EXECUTE ON FUNCTIONS TO dp_analytics_reader;
