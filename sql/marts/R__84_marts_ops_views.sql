-- =============================================================================
-- Operational marts: pipeline runs, data quality, freshness, inventory
-- =============================================================================
-- Exposes curated ops metadata to the read-only dashboard role without granting
-- it access to the ops schema itself.

CREATE OR REPLACE VIEW marts.v_etl_runs AS
SELECT run_id, run_type, batch_id, status, started_at, finished_at, duration_ms,
       rows_received, rows_valid, rows_rejected, rows_duplicate, rows_inserted, rows_updated, rows_unchanged,
       message, error_class, left(error_detail, 500) AS error_detail
FROM ops.etl_run;

CREATE OR REPLACE VIEW marts.v_etl_steps AS
SELECT s.run_id, r.batch_id, s.step_name, s.status, s.started_at, s.finished_at, s.duration_ms,
       s.rows_affected, s.details
FROM ops.etl_step_log s JOIN ops.etl_run r USING (run_id);

CREATE OR REPLACE VIEW marts.v_batches AS
SELECT m.batch_id, m.profile, m.sequence_no, m.status, m.extracted_at, m.first_received_at,
       m.ingested_at, m.published_at, m.publish_run_id, m.content_checksum,
       (SELECT sum(value::bigint) FROM jsonb_each_text(m.record_counts)) AS source_records,
       (SELECT count(*) FROM ops.etl_run r WHERE r.batch_id = m.batch_id AND r.run_type = 'LOAD') AS load_attempts
FROM ops.batch_manifest m;

CREATE OR REPLACE VIEW marts.v_batch_entity_stats AS
SELECT s.run_id, s.batch_id, s.entity, s.received, s.valid, s.rejected, s.duplicates,
       s.inserted, s.updated, s.unchanged, r.status AS run_status, r.started_at
FROM ops.batch_entity_stats s JOIN ops.etl_run r USING (run_id);

CREATE OR REPLACE VIEW marts.v_pipeline_health AS
SELECT count(*) FILTER (WHERE run_type = 'LOAD') AS load_runs,
       count(*) FILTER (WHERE run_type = 'LOAD' AND status = 'SUCCEEDED') AS succeeded,
       count(*) FILTER (WHERE run_type = 'LOAD' AND status = 'FAILED') AS failed,
       count(*) FILTER (WHERE run_type = 'LOAD' AND status = 'SKIPPED') AS skipped_replays,
       count(*) FILTER (WHERE run_type = 'LOAD' AND status = 'REJECTED') AS rejected_batches,
       round(100.0 * count(*) FILTER (WHERE run_type = 'LOAD' AND status IN ('SUCCEEDED', 'SKIPPED'))
             / nullif(count(*) FILTER (WHERE run_type = 'LOAD'), 0), 2) AS success_rate_pct,
       round(avg(duration_ms) FILTER (WHERE run_type = 'LOAD' AND status = 'SUCCEEDED'), 0) AS avg_load_ms,
       max(finished_at) FILTER (WHERE run_type = 'LOAD' AND status = 'SUCCEEDED') AS last_successful_load
FROM ops.etl_run;

CREATE OR REPLACE VIEW marts.v_dq_results AS
SELECT d.result_id, d.run_id, d.batch_id, d.check_id, d.check_name, c.category, d.severity, d.status,
       d.violation_count, d.diagnostics, d.executed_at, c.description
FROM ops.dq_result d JOIN ops.dq_check c USING (check_id);

-- Latest evaluation of every check.
CREATE OR REPLACE VIEW marts.v_dq_latest AS
SELECT DISTINCT ON (check_id) *
FROM marts.v_dq_results
ORDER BY check_id, executed_at DESC, result_id DESC;

-- Rejected records summarised; samples have direct identifiers removed.
CREATE OR REPLACE VIEW marts.v_rejected_summary AS
SELECT batch_id, source_entity, error_category, count(*) AS rejected_records,
       min(reason) AS example_reason, max(rejected_at) AS last_rejected_at
FROM ops.rejected_record
GROUP BY batch_id, source_entity, error_category;

CREATE OR REPLACE VIEW marts.v_rejected_samples AS
SELECT rejected_id, batch_id, source_entity, source_record_id, source_row_number, error_category, reason,
       original_record - 'full_name' - 'email' AS original_record_redacted, rejected_at
FROM ops.rejected_record;

-- Freshness: what the warehouse and each materialized view currently reflect.
CREATE OR REPLACE VIEW marts.v_data_freshness AS
SELECT (SELECT max(published_at) FROM ops.batch_manifest WHERE status = 'PUBLISHED') AS last_published_at,
       (SELECT batch_id FROM ops.batch_manifest WHERE status = 'PUBLISHED'
         ORDER BY published_at DESC LIMIT 1) AS last_published_batch,
       (SELECT max(extracted_at) FROM ops.batch_manifest WHERE status = 'PUBLISHED') AS source_extracted_at,
       (SELECT max(order_ts) FROM warehouse.fact_sales) AS latest_order_ts,
       (SELECT max(refreshed_at) FROM ops.mview_refresh_log) AS marts_refreshed_at,
       now() AS checked_at;

CREATE OR REPLACE VIEW marts.v_mview_freshness AS
SELECT DISTINCT ON (l.mview_name) l.mview_name, l.refreshed_at, l.duration_ms, l.row_count, l.run_id, r.batch_id
FROM ops.mview_refresh_log l LEFT JOIN ops.etl_run r USING (run_id)
ORDER BY l.mview_name, l.refreshed_at DESC;

-- Exact row counts for the warehouse model (used by the Architecture page).
CREATE OR REPLACE VIEW marts.v_warehouse_row_counts AS
SELECT 'warehouse' AS schema_name, 'fact_sales' AS table_name, count(*) AS row_count FROM warehouse.fact_sales
UNION ALL SELECT 'warehouse', 'dim_customer', count(*) FROM warehouse.dim_customer
UNION ALL SELECT 'warehouse', 'dim_product', count(*) FROM warehouse.dim_product
UNION ALL SELECT 'warehouse', 'dim_region', count(*) FROM warehouse.dim_region
UNION ALL SELECT 'warehouse', 'dim_channel', count(*) FROM warehouse.dim_channel
UNION ALL SELECT 'warehouse', 'dim_category', count(*) FROM warehouse.dim_category
UNION ALL SELECT 'warehouse', 'dim_date', count(*) FROM warehouse.dim_date
UNION ALL SELECT 'warehouse', 'dim_order_status', count(*) FROM warehouse.dim_order_status
UNION ALL SELECT 'staging', 'order_items', count(*) FROM staging.order_items
UNION ALL SELECT 'staging', 'orders', count(*) FROM staging.orders
UNION ALL SELECT 'staging', 'customers', count(*) FROM staging.customers
UNION ALL SELECT 'staging', 'products', count(*) FROM staging.products
UNION ALL SELECT 'raw', 'order_items', count(*) FROM raw.order_items
UNION ALL SELECT 'raw', 'orders', count(*) FROM raw.orders
UNION ALL SELECT 'ops', 'rejected_record', count(*) FROM ops.rejected_record;

-- Storage footprint of every layer (approximate rows from statistics).
CREATE OR REPLACE VIEW marts.v_storage_inventory AS
SELECT n.nspname AS schema_name, c.relname AS object_name,
       CASE c.relkind WHEN 'r' THEN 'table' WHEN 'm' THEN 'materialized view' END AS object_type,
       greatest(c.reltuples, 0)::bigint AS approx_rows,
       pg_total_relation_size(c.oid) AS total_bytes,
       pg_size_pretty(pg_total_relation_size(c.oid)) AS total_size
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname IN ('raw', 'staging', 'warehouse', 'marts', 'ops') AND c.relkind IN ('r', 'm');


-- =============================================================================
-- Refresh of materialized views (called by the loader inside the publish txn)
-- =============================================================================
-- REFRESH requires ownership in PostgreSQL 16, so this SECURITY DEFINER function
-- (owned by the migration role, pinned search_path) is the only refresh entry
-- point, executable by the ETL role only. ANALYZE keeps planner statistics
-- current after each load.
CREATE OR REPLACE FUNCTION ops.refresh_marts(p_run_id bigint)
RETURNS TABLE (mview_name text, duration_ms numeric, row_count bigint)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS
$fn$
DECLARE
    v_mv text;
    v_start timestamptz;
BEGIN
    ANALYZE warehouse.fact_sales;
    ANALYZE warehouse.dim_customer;
    ANALYZE warehouse.dim_product;
    ANALYZE staging.order_items;
    ANALYZE staging.orders;

    FOREACH v_mv IN ARRAY ARRAY['marts.mv_monthly_revenue', 'marts.mv_product_summary', 'marts.mv_customer_summary']
    LOOP
        v_start := clock_timestamp();
        EXECUTE format('REFRESH MATERIALIZED VIEW CONCURRENTLY %s', v_mv::regclass);
        mview_name  := v_mv;
        duration_ms := round((extract(epoch FROM clock_timestamp() - v_start) * 1000)::numeric, 3);
        EXECUTE format('SELECT count(*) FROM %s', v_mv::regclass) INTO row_count;
        INSERT INTO ops.mview_refresh_log (run_id, mview_name, duration_ms, row_count)
        VALUES (p_run_id, v_mv, refresh_marts.duration_ms, refresh_marts.row_count);
        RETURN NEXT;
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION ops.refresh_marts(bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.refresh_marts(bigint) TO dp_etl_writer;

-- ---------------------------------------------------------------- source-to-warehouse reconciliation
-- Compares the validated latest source state (staging) with what the warehouse publishes.
-- Every row should show difference = 0; DQ013 enforces the same rule as a publish gate.
CREATE OR REPLACE VIEW marts.v_reconciliation AS
SELECT 'order item count' AS measure,
       (SELECT count(*) FROM staging.order_items)::numeric AS source_value,
       (SELECT count(*) FROM warehouse.fact_sales)::numeric AS warehouse_value
UNION ALL
SELECT 'order count',
       (SELECT count(DISTINCT order_id) FROM staging.order_items)::numeric,
       (SELECT count(DISTINCT order_id) FROM warehouse.fact_sales)::numeric
UNION ALL
SELECT 'net sales (all statuses, INR)',
       (SELECT coalesce(sum(quantity * unit_price - discount_amount), 0) FROM staging.order_items),
       (SELECT coalesce(sum(net_sales_amount), 0) FROM warehouse.fact_sales)
UNION ALL
SELECT 'units',
       (SELECT coalesce(sum(quantity), 0) FROM staging.order_items)::numeric,
       (SELECT coalesce(sum(quantity), 0) FROM warehouse.fact_sales)::numeric
UNION ALL
SELECT 'shipping fees of orders with lines (INR)',
       (SELECT coalesce(sum(o.shipping_fee), 0) FROM staging.orders o
         WHERE EXISTS (SELECT 1 FROM staging.order_items i WHERE i.order_id = o.order_id)),
       (SELECT coalesce(sum(allocated_shipping_amount), 0) FROM warehouse.fact_sales)
UNION ALL
SELECT 'current customers',
       (SELECT count(*) FROM staging.customers)::numeric,
       (SELECT count(*) FROM warehouse.dim_customer WHERE is_current)::numeric
UNION ALL
SELECT 'current products',
       (SELECT count(*) FROM staging.products)::numeric,
       (SELECT count(*) FROM warehouse.dim_product WHERE is_current)::numeric;
COMMENT ON VIEW marts.v_reconciliation IS 'Staging (validated source state) vs warehouse totals; difference must be zero.';
