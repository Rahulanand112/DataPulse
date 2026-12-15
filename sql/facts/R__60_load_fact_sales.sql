-- =============================================================================
-- fact_sales loader (grain: one row per order item)
-- =============================================================================
-- 1. Affected orders = orders staged by this batch UNION orders of items staged by
--    this batch. Every line of an affected order is rebuilt from staging, so an
--    order-level change (status, shipping fee, customer) reaches all its lines
--    and shipping is re-allocated consistently.
-- 2. Dimension keys are resolved POINT-IN-TIME: the customer/product version
--    whose half-open interval contains order_ts. Never "the current version".
-- 3. Measures are computed in SQL with exact NUMERIC arithmetic.
-- 4. UPSERT on the natural key order_item_id. Rows are only rewritten when a
--    tracked column actually differs (IS DISTINCT FROM), so replays are no-ops.

CREATE OR REPLACE FUNCTION warehouse.load_fact_sales(p_batch_id text)
RETURNS staging.load_stats
LANGUAGE plpgsql AS
$fn$
DECLARE
    v_stats staging.load_stats := ROW('fact_sales', 0, 0, 0, 0, 0, 0, 0);
    v_ingested_at timestamptz;
BEGIN
    SELECT coalesce(m.ingested_at, now()) INTO STRICT v_ingested_at
    FROM ops.batch_manifest m WHERE m.batch_id = p_batch_id;

    DROP TABLE IF EXISTS pg_temp._fact_src;
    CREATE TEMP TABLE _fact_src ON COMMIT DROP AS
    WITH affected AS (
        SELECT order_id FROM staging.orders WHERE last_batch_id = p_batch_id
        UNION
        SELECT order_id FROM staging.order_items WHERE last_batch_id = p_batch_id
    ),
    lines AS (
        SELECT i.order_item_id, i.order_id, o.customer_id, i.product_id, o.ship_state_code, o.channel_code,
               o.order_ts, o.status, i.quantity, i.unit_price, i.discount_amount, o.shipping_fee,
               greatest(i.updated_at, o.updated_at) AS source_updated_at,
               (i.quantity * i.unit_price)::numeric(14, 2) AS gross_sales_amount
        FROM affected a
        JOIN staging.orders o      ON o.order_id = a.order_id
        JOIN staging.order_items i ON i.order_id = a.order_id
    ),
    -- Proportional shipping allocation; rounding remainder goes to the largest
    -- line (ties: lowest order_item_id) so the order total is exact.
    alloc AS (
        SELECT l.*,
               round(l.shipping_fee *
                     CASE WHEN sum(l.gross_sales_amount) OVER w = 0
                          THEN 1.0 / count(*) OVER w
                          ELSE l.gross_sales_amount / sum(l.gross_sales_amount) OVER w END, 2) AS alloc_rounded,
               row_number() OVER (PARTITION BY l.order_id ORDER BY l.gross_sales_amount DESC, l.order_item_id) AS alloc_rank
        FROM lines l
        WINDOW w AS (PARTITION BY l.order_id)
    )
    SELECT a.*,
           a.alloc_rounded + CASE WHEN a.alloc_rank = 1
                                  THEN a.shipping_fee - sum(a.alloc_rounded) OVER (PARTITION BY a.order_id)
                                  ELSE 0 END AS allocated_shipping_amount
    FROM alloc a;

    SELECT count(*) INTO v_stats.received FROM _fact_src;

    DROP TABLE IF EXISTS pg_temp._fact_resolved;
    CREATE TEMP TABLE _fact_resolved ON COMMIT DROP AS
    SELECT f.order_id, f.order_item_id,
           dc.customer_key, dp.product_key, dr.region_key, dch.channel_key,
           staging.ist_date_key(f.order_ts) AS order_date_key,
           f.order_ts, f.status AS status_code,
           f.quantity, f.unit_price AS unit_sale_price, f.discount_amount,
           dp.unit_cost,
           f.gross_sales_amount,
           (f.gross_sales_amount - f.discount_amount)::numeric(14, 2)                     AS net_sales_amount,
           (f.quantity * dp.unit_cost)::numeric(14, 2)                                    AS cogs_amount,
           (f.gross_sales_amount - f.discount_amount - f.quantity * dp.unit_cost)::numeric(14, 2) AS gross_profit_amount,
           f.allocated_shipping_amount::numeric(12, 2) AS allocated_shipping_amount,
           f.source_updated_at
    FROM _fact_src f
    LEFT JOIN warehouse.dim_customer dc
           ON dc.customer_id = f.customer_id
          AND f.order_ts >= dc.effective_from AND f.order_ts < dc.effective_to
    LEFT JOIN warehouse.dim_product dp
           ON dp.product_id = f.product_id
          AND f.order_ts >= dp.effective_from AND f.order_ts < dp.effective_to
    LEFT JOIN warehouse.dim_region dr   ON dr.state_code = f.ship_state_code
    LEFT JOIN warehouse.dim_channel dch ON dch.channel_code = f.channel_code;

    -- Lines whose dimensions cannot be resolved are NOT published; the critical
    -- reconciliation check (DQ013) will then fail and roll back the batch.
    SELECT count(*) INTO v_stats.rejected FROM _fact_resolved
    WHERE num_nulls(customer_key, product_key, region_key, channel_key) > 0;

    WITH up AS (
        INSERT INTO warehouse.fact_sales AS t
               (order_id, order_item_id, customer_key, product_key, region_key, channel_key, order_date_key,
                order_ts, status_code, quantity, unit_sale_price, discount_amount, unit_cost,
                gross_sales_amount, net_sales_amount, cogs_amount, gross_profit_amount,
                allocated_shipping_amount, source_updated_at, ingested_at, batch_id, first_batch_id)
        SELECT r.order_id, r.order_item_id, r.customer_key, r.product_key, r.region_key, r.channel_key,
               r.order_date_key, r.order_ts, r.status_code, r.quantity, r.unit_sale_price, r.discount_amount,
               r.unit_cost, r.gross_sales_amount, r.net_sales_amount, r.cogs_amount, r.gross_profit_amount,
               r.allocated_shipping_amount, r.source_updated_at, v_ingested_at, p_batch_id, p_batch_id
        FROM _fact_resolved r
        WHERE num_nulls(r.customer_key, r.product_key, r.region_key, r.channel_key) = 0
        ON CONFLICT (order_item_id) DO UPDATE
           SET order_id = EXCLUDED.order_id, customer_key = EXCLUDED.customer_key,
               product_key = EXCLUDED.product_key, region_key = EXCLUDED.region_key,
               channel_key = EXCLUDED.channel_key, order_date_key = EXCLUDED.order_date_key,
               order_ts = EXCLUDED.order_ts, status_code = EXCLUDED.status_code,
               quantity = EXCLUDED.quantity, unit_sale_price = EXCLUDED.unit_sale_price,
               discount_amount = EXCLUDED.discount_amount, unit_cost = EXCLUDED.unit_cost,
               gross_sales_amount = EXCLUDED.gross_sales_amount, net_sales_amount = EXCLUDED.net_sales_amount,
               cogs_amount = EXCLUDED.cogs_amount, gross_profit_amount = EXCLUDED.gross_profit_amount,
               allocated_shipping_amount = EXCLUDED.allocated_shipping_amount,
               source_updated_at = EXCLUDED.source_updated_at, ingested_at = EXCLUDED.ingested_at,
               batch_id = EXCLUDED.batch_id, dw_updated_at = now()
         WHERE (t.order_id, t.customer_key, t.product_key, t.region_key, t.channel_key, t.order_date_key,
                t.order_ts, t.status_code, t.quantity, t.unit_sale_price, t.discount_amount, t.unit_cost,
                t.allocated_shipping_amount)
               IS DISTINCT FROM
               (EXCLUDED.order_id, EXCLUDED.customer_key, EXCLUDED.product_key, EXCLUDED.region_key,
                EXCLUDED.channel_key, EXCLUDED.order_date_key, EXCLUDED.order_ts, EXCLUDED.status_code,
                EXCLUDED.quantity, EXCLUDED.unit_sale_price, EXCLUDED.discount_amount, EXCLUDED.unit_cost,
                EXCLUDED.allocated_shipping_amount)
        RETURNING (xmax = 0) AS is_insert
    )
    SELECT count(*) FILTER (WHERE is_insert), count(*) FILTER (WHERE NOT is_insert)
      INTO v_stats.inserted, v_stats.updated FROM up;

    v_stats.valid := v_stats.received - v_stats.rejected;
    v_stats.unchanged := v_stats.valid - v_stats.inserted - v_stats.updated;
    RETURN v_stats;
END
$fn$;
