-- =============================================================================
-- Data-quality framework: check catalogue + evaluator
-- =============================================================================
-- Every check is a SQL statement that returns ONE row (violations bigint,
-- diagnostics jsonb) and receives the batch id as $1. CRITICAL checks guard
-- warehouse integrity: any failure aborts the publishing transaction.
-- WARNING checks describe source-data problems that were safely quarantined.
--
-- Diagnostics carry at most 5 sample keys: jsonb_path_query_array(..., '$[0 to 4]').

INSERT INTO ops.dq_check (check_id, check_name, category, severity, description, check_sql) VALUES
('DQ001', 'fact_unique_order_item', 'uniqueness', 'CRITICAL',
 'Each source order item appears exactly once in fact_sales (no duplicate facts).',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT order_item_id AS k FROM warehouse.fact_sales GROUP BY order_item_id HAVING count(*) > 1) v$q$),

('DQ002', 'fact_required_fields', 'completeness', 'CRITICAL',
 'Required fact columns are populated.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT sales_key AS k FROM warehouse.fact_sales
          WHERE num_nulls(order_id, order_item_id, customer_key, product_key, region_key, channel_key,
                          order_date_key, order_ts, status_code, quantity, unit_sale_price, discount_amount,
                          unit_cost, net_sales_amount, batch_id) > 0) v$q$),

('DQ003', 'fact_no_orphan_dimension_refs', 'referential_integrity', 'CRITICAL',
 'Every fact row references existing dimension rows.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT f.sales_key AS k FROM warehouse.fact_sales f
          WHERE NOT EXISTS (SELECT 1 FROM warehouse.dim_customer d WHERE d.customer_key = f.customer_key)
             OR NOT EXISTS (SELECT 1 FROM warehouse.dim_product d WHERE d.product_key = f.product_key)
             OR NOT EXISTS (SELECT 1 FROM warehouse.dim_region d WHERE d.region_key = f.region_key)
             OR NOT EXISTS (SELECT 1 FROM warehouse.dim_channel d WHERE d.channel_key = f.channel_key)
             OR NOT EXISTS (SELECT 1 FROM warehouse.dim_date d WHERE d.date_key = f.order_date_key)) v$q$),

('DQ004', 'fact_non_negative_amounts', 'validity', 'CRITICAL',
 'Prices, discounts, costs, revenue and shipping are never negative.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT order_item_id AS k FROM warehouse.fact_sales
          WHERE least(unit_sale_price, discount_amount, unit_cost, gross_sales_amount, net_sales_amount,
                      cogs_amount, allocated_shipping_amount) < 0) v$q$),

('DQ005', 'fact_positive_quantity', 'validity', 'CRITICAL',
 'Quantities are strictly positive.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT order_item_id AS k FROM warehouse.fact_sales WHERE quantity <= 0) v$q$),

('DQ006', 'fact_valid_status', 'validity', 'CRITICAL',
 'Order statuses belong to the governed status list.',
 $q$SELECT count(*)::bigint, jsonb_build_object('statuses', coalesce(jsonb_agg(DISTINCT k), '[]'))
    FROM (SELECT f.status_code AS k FROM warehouse.fact_sales f
          LEFT JOIN warehouse.dim_order_status s USING (status_code) WHERE s.status_code IS NULL) v$q$),

('DQ007', 'fact_valid_dates', 'validity', 'CRITICAL',
 'order_date_key equals the IST date of order_ts, and no order is later than its source update or the batch extraction time.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT f.order_item_id AS k FROM warehouse.fact_sales f
          JOIN ops.batch_manifest m ON m.batch_id = f.batch_id
          WHERE f.order_date_key <> staging.ist_date_key(f.order_ts)
             OR f.order_ts > f.source_updated_at
             OR f.order_ts > m.extracted_at) v$q$),

('DQ008', 'scd2_single_current_version', 'scd2', 'CRITICAL',
 'Exactly one current version per customer_id and per product_id.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT 'customer:' || customer_id AS k FROM warehouse.dim_customer
          GROUP BY customer_id HAVING count(*) FILTER (WHERE is_current) <> 1
          UNION ALL
          SELECT 'product:' || product_id FROM warehouse.dim_product
          GROUP BY product_id HAVING count(*) FILTER (WHERE is_current) <> 1) v$q$),

('DQ009', 'scd2_contiguous_non_overlapping', 'scd2', 'CRITICAL',
 'SCD2 versions are ordered, never overlap and leave no gaps (next.effective_from = previous.effective_to).',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT 'customer:' || customer_id || ' v' || version AS k
          FROM (SELECT customer_id, version, effective_to,
                       lead(effective_from) OVER (PARTITION BY customer_id ORDER BY version) AS next_from
                FROM warehouse.dim_customer) c
          WHERE next_from IS NOT NULL AND next_from <> effective_to
          UNION ALL
          SELECT 'product:' || product_id || ' v' || version
          FROM (SELECT product_id, version, effective_to,
                       lead(effective_from) OVER (PARTITION BY product_id ORDER BY version) AS next_from
                FROM warehouse.dim_product) p
          WHERE next_from IS NOT NULL AND next_from <> effective_to) v$q$),

('DQ010', 'fact_revenue_calculation', 'accuracy', 'CRITICAL',
 'gross = quantity x unit_sale_price and net = gross - discount for every line.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT order_item_id AS k FROM warehouse.fact_sales
          WHERE gross_sales_amount <> quantity * unit_sale_price
             OR net_sales_amount <> gross_sales_amount - discount_amount) v$q$),

('DQ011', 'fact_cost_profit_calculation', 'accuracy', 'CRITICAL',
 'unit_cost equals the referenced product version cost; cogs = quantity x unit_cost; profit = net - cogs.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT f.order_item_id AS k FROM warehouse.fact_sales f
          JOIN warehouse.dim_product p ON p.product_key = f.product_key
          WHERE f.unit_cost <> p.unit_cost
             OR f.cogs_amount <> f.quantity * f.unit_cost
             OR f.gross_profit_amount <> f.net_sales_amount - f.cogs_amount) v$q$),

('DQ012', 'shipping_allocation_reconciles', 'accuracy', 'CRITICAL',
 'Allocated shipping per order sums exactly to the order shipping fee.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT f.order_id AS k FROM warehouse.fact_sales f
          JOIN staging.orders o ON o.order_id = f.order_id
          GROUP BY f.order_id, o.shipping_fee
          HAVING sum(f.allocated_shipping_amount) <> o.shipping_fee) v$q$),

('DQ013', 'source_to_warehouse_reconciliation', 'reconciliation', 'CRITICAL',
 'Every validated staged order item is published exactly once with identical quantity and net value, and nothing else is.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT coalesce(i.order_item_id, f.order_item_id) AS k
          FROM staging.order_items i
          FULL JOIN warehouse.fact_sales f ON f.order_item_id = i.order_item_id
          LEFT JOIN staging.orders o ON o.order_id = i.order_id
          WHERE i.order_item_id IS NULL OR f.order_item_id IS NULL
             OR f.quantity <> i.quantity
             OR f.net_sales_amount <> i.quantity * i.unit_price - i.discount_amount
             OR f.status_code <> o.status) v$q$),

('DQ014', 'batch_record_accounting', 'reconciliation', 'CRITICAL',
 'Every raw row of the batch is either quarantined in ops.rejected_record or represented in staging.',
 $q$WITH rej AS (SELECT raw_id, source_entity FROM ops.rejected_record WHERE batch_id = $1),
    lost AS (
        SELECT 'customers:' || r.raw_id AS k FROM raw.customers r WHERE r.batch_id = $1
           AND NOT EXISTS (SELECT 1 FROM rej WHERE rej.raw_id = r.raw_id AND rej.source_entity = 'customers')
           AND NOT EXISTS (SELECT 1 FROM staging.customers s WHERE s.customer_id = upper(staging.clean_text(r.customer_id)))
        UNION ALL
        SELECT 'products:' || r.raw_id FROM raw.products r WHERE r.batch_id = $1
           AND NOT EXISTS (SELECT 1 FROM rej WHERE rej.raw_id = r.raw_id AND rej.source_entity = 'products')
           AND NOT EXISTS (SELECT 1 FROM staging.products s WHERE s.product_id = upper(staging.clean_text(r.product_id)))
        UNION ALL
        SELECT 'orders:' || r.raw_id FROM raw.orders r WHERE r.batch_id = $1
           AND NOT EXISTS (SELECT 1 FROM rej WHERE rej.raw_id = r.raw_id AND rej.source_entity = 'orders')
           AND NOT EXISTS (SELECT 1 FROM staging.orders s WHERE s.order_id = upper(staging.clean_text(r.order_id)))
        UNION ALL
        SELECT 'order_items:' || r.raw_id FROM raw.order_items r WHERE r.batch_id = $1
           AND NOT EXISTS (SELECT 1 FROM rej WHERE rej.raw_id = r.raw_id AND rej.source_entity = 'order_items')
           AND NOT EXISTS (SELECT 1 FROM staging.order_items s WHERE s.order_item_id = upper(staging.clean_text(r.order_item_id)))
        UNION ALL
        SELECT 'regions:' || r.raw_id FROM raw.regions r WHERE r.batch_id = $1
           AND NOT EXISTS (SELECT 1 FROM rej WHERE rej.raw_id = r.raw_id AND rej.source_entity = 'regions')
           AND NOT EXISTS (SELECT 1 FROM staging.regions s WHERE s.state_code = upper(staging.clean_text(r.state_code)))
        UNION ALL
        SELECT 'channels:' || r.raw_id FROM raw.channels r WHERE r.batch_id = $1
           AND NOT EXISTS (SELECT 1 FROM rej WHERE rej.raw_id = r.raw_id AND rej.source_entity = 'channels')
           AND NOT EXISTS (SELECT 1 FROM staging.channels s WHERE s.channel_code = upper(staging.clean_text(r.channel_code)))
        UNION ALL
        SELECT 'categories:' || r.raw_id FROM raw.categories r WHERE r.batch_id = $1
           AND NOT EXISTS (SELECT 1 FROM rej WHERE rej.raw_id = r.raw_id AND rej.source_entity = 'categories')
           AND NOT EXISTS (SELECT 1 FROM staging.categories s WHERE s.category_id = upper(staging.clean_text(r.category_id)))
        UNION ALL
        SELECT 'suppliers:' || r.raw_id FROM raw.suppliers r WHERE r.batch_id = $1
           AND NOT EXISTS (SELECT 1 FROM rej WHERE rej.raw_id = r.raw_id AND rej.source_entity = 'suppliers')
           AND NOT EXISTS (SELECT 1 FROM staging.suppliers s WHERE s.supplier_id = upper(staging.clean_text(r.supplier_id)))
    )
    SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM lost$q$),

('DQ015', 'idempotent_batch_publication', 'idempotency', 'CRITICAL',
 'No batch has been published by more than one successful LOAD run, and every fact row comes from a known batch.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT batch_id AS k FROM ops.etl_run
          WHERE run_type = 'LOAD' AND status = 'SUCCEEDED'
          GROUP BY batch_id HAVING count(*) > 1
          UNION ALL
          SELECT DISTINCT f.batch_id FROM warehouse.fact_sales f
          WHERE NOT EXISTS (SELECT 1 FROM ops.batch_manifest m
                            WHERE m.batch_id = f.batch_id AND (m.status = 'PUBLISHED' OR m.batch_id = $1))) v$q$),

('DQ016', 'category_hierarchy_acyclic_complete', 'referential_integrity', 'CRITICAL',
 'The category hierarchy contains no cycles and every staged category is reachable from a root.',
 $q$WITH RECURSIVE tree AS (
        SELECT category_id, parent_category_id FROM staging.categories WHERE parent_category_id IS NULL
        UNION ALL
        SELECT c.category_id, c.parent_category_id FROM staging.categories c JOIN tree t ON c.parent_category_id = t.category_id
    ) CYCLE category_id SET is_cycle USING path
    SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT category_id AS k FROM tree WHERE is_cycle
          UNION ALL
          SELECT s.category_id FROM staging.categories s
          WHERE NOT EXISTS (SELECT 1 FROM tree t WHERE t.category_id = s.category_id AND NOT t.is_cycle)) v$q$),

('DQ017', 'fact_point_in_time_dimension_keys', 'scd2', 'CRITICAL',
 'Each fact references the customer and product versions valid at order_ts (historical attribution).',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT f.order_item_id AS k FROM warehouse.fact_sales f
          JOIN warehouse.dim_customer c ON c.customer_key = f.customer_key
          JOIN warehouse.dim_product p ON p.product_key = f.product_key
          WHERE NOT (f.order_ts >= c.effective_from AND f.order_ts < c.effective_to)
             OR NOT (f.order_ts >= p.effective_from AND f.order_ts < p.effective_to)) v$q$),

('DQ018', 'dimension_current_matches_staging', 'reconciliation', 'CRITICAL',
 'The current SCD2 version of every customer/product carries the latest staged Type 2 attributes.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT 'customer:' || s.customer_id AS k FROM staging.customers s
          LEFT JOIN warehouse.dim_customer d ON d.customer_id = s.customer_id AND d.is_current
          WHERE d.customer_key IS NULL OR d.scd2_hash <> md5(concat_ws('|', s.segment, s.city, s.state_code))
          UNION ALL
          SELECT 'product:' || s.product_id FROM staging.products s
          LEFT JOIN warehouse.dim_product d ON d.product_id = s.product_id AND d.is_current
          WHERE d.product_key IS NULL
             OR d.scd2_hash <> md5(concat_ws('|', s.list_price, s.unit_cost, s.category_id, s.supplier_id))) v$q$),

-- ----------------------------------------------------------------- warnings
('DQ101', 'batch_rejected_records', 'source_quality', 'WARNING',
 'Source records quarantined for this batch (all categories).',
 $q$SELECT count(*)::bigint,
           coalesce((SELECT jsonb_object_agg(error_category, n) FROM
                     (SELECT error_category, count(*) AS n FROM ops.rejected_record WHERE batch_id = $1
                      GROUP BY error_category) x), '{}'::jsonb)
    FROM ops.rejected_record WHERE batch_id = $1$q$),

('DQ102', 'entity_rejection_rate_above_5pct', 'source_quality', 'WARNING',
 'Entities whose rejection rate in this batch exceeds 5% of received rows.',
 $q$WITH rec AS (
        SELECT 'customers' AS e, count(*) AS n FROM raw.customers WHERE batch_id = $1
        UNION ALL SELECT 'products', count(*) FROM raw.products WHERE batch_id = $1
        UNION ALL SELECT 'orders', count(*) FROM raw.orders WHERE batch_id = $1
        UNION ALL SELECT 'order_items', count(*) FROM raw.order_items WHERE batch_id = $1),
    rej AS (SELECT source_entity AS e, count(*) AS n FROM ops.rejected_record
            WHERE batch_id = $1 AND error_category <> 'MALFORMED_ROW' GROUP BY source_entity)
    SELECT count(*)::bigint, coalesce(jsonb_object_agg(rec.e, round(100.0 * rej.n / rec.n, 2)), '{}'::jsonb)
    FROM rec JOIN rej USING (e)
    WHERE rec.n > 0 AND rej.n::numeric / rec.n > 0.05$q$),

('DQ103', 'late_or_conflicting_dimension_changes', 'scd2', 'WARNING',
 'Out-of-order or conflicting customer/product changes quarantined instead of corrupting SCD2 history.',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(source_record_id), '[]'), '$[0 to 4]'))
    FROM ops.rejected_record
    WHERE batch_id = $1 AND error_category IN ('LATE_ARRIVING_CHANGE', 'CONFLICTING_VERSION')$q$),

('DQ104', 'stale_transaction_records', 'source_quality', 'WARNING',
 'Order / item versions older than the stored version (ignored).',
 $q$SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(source_record_id), '[]'), '$[0 to 4]'))
    FROM ops.rejected_record WHERE batch_id = $1 AND error_category = 'STALE_RECORD'$q$),

('DQ105', 'data_freshness_lag', 'freshness', 'WARNING',
 'Latest published order is more than 3 days older than the batch extraction time.',
 $q$SELECT (CASE WHEN max(f.order_ts) < m.extracted_at - interval '3 days' THEN 1 ELSE 0 END)::bigint,
           jsonb_build_object('latest_order_ts', max(f.order_ts), 'extracted_at', m.extracted_at)
    FROM ops.batch_manifest m CROSS JOIN warehouse.fact_sales f
    WHERE m.batch_id = $1
    GROUP BY m.extracted_at$q$)

ON CONFLICT (check_id) DO UPDATE
   SET check_name = EXCLUDED.check_name, category = EXCLUDED.category, severity = EXCLUDED.severity,
       description = EXCLUDED.description, check_sql = EXCLUDED.check_sql;


-- Evaluates every enabled check against the current (uncommitted) state of the
-- publishing transaction. It does NOT persist results: the orchestrator stores
-- them through an autocommit connection so they survive a rollback.
CREATE OR REPLACE FUNCTION ops.evaluate_quality_checks(p_batch_id text)
RETURNS TABLE (check_id text, check_name text, severity text, status text,
               violation_count bigint, diagnostics jsonb, duration_ms numeric)
LANGUAGE plpgsql AS
$fn$
DECLARE
    r ops.dq_check%ROWTYPE;
    v_count bigint;
    v_diag jsonb;
    v_start timestamptz;
BEGIN
    FOR r IN SELECT c.* FROM ops.dq_check c WHERE c.enabled ORDER BY c.check_id LOOP
        v_start := clock_timestamp();
        -- check_sql comes from the governed catalogue (writable only by the
        -- migration role); the batch id is passed as a bind parameter.
        EXECUTE r.check_sql INTO v_count, v_diag USING p_batch_id;
        check_id        := r.check_id;
        check_name      := r.check_name;
        severity        := r.severity;
        violation_count := coalesce(v_count, 0);
        status          := CASE WHEN coalesce(v_count, 0) = 0 THEN 'PASS' ELSE 'FAIL' END;
        diagnostics     := v_diag;
        duration_ms     := round((extract(epoch FROM clock_timestamp() - v_start) * 1000)::numeric, 3);
        RETURN NEXT;
    END LOOP;
END
$fn$;
