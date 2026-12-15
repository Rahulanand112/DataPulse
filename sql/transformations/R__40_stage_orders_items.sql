-- =============================================================================
-- Staging of transactional entities: orders and order items
-- =============================================================================
-- Orders are staged before items, so an item can reference an order delivered
-- in the same batch. An order (or item) that fails validation is quarantined;
-- items of a quarantined order then fail the order foreign-key rule, which keeps
-- the warehouse free of orphan lines.
-- Corrections: a newer updated_at with different content updates the staged row
-- and the fact loader republishes every line of the affected order.

-- ---------------------------------------------------------------------- orders
CREATE OR REPLACE FUNCTION staging.stage_orders(p_batch_id text, p_run_id bigint)
RETURNS staging.load_stats LANGUAGE plpgsql AS
$fn$
DECLARE
    v_extracted_at timestamptz;
    v_min_date date;
    v_max_date date;
    v_stats staging.load_stats;
BEGIN
    SELECT m.extracted_at INTO STRICT v_extracted_at FROM ops.batch_manifest m WHERE m.batch_id = p_batch_id;
    SELECT min(full_date), max(full_date) INTO v_min_date, v_max_date FROM warehouse.dim_date;

    DROP TABLE IF EXISTS pg_temp._in_orders;
    CREATE TEMP TABLE _in_orders ON COMMIT DROP AS
    WITH typed AS (
        SELECT r.raw_id, r.source_row_number,
               to_jsonb(r) - 'raw_id' - 'batch_id' - 'ingested_at' AS original,
               upper(staging.clean_text(r.order_id))        AS order_id,
               upper(staging.clean_text(r.customer_id))     AS customer_id,
               staging.clean_text(r.order_ts)               AS order_ts_raw,
               upper(staging.clean_text(r.channel_code))    AS channel_code,
               upper(staging.clean_text(r.ship_state_code)) AS ship_state_code,
               upper(staging.clean_text(r.status))          AS status,
               staging.clean_text(r.shipping_fee)           AS shipping_fee_raw,
               staging.clean_text(r.updated_at)             AS updated_at_raw
        FROM raw.orders r
        WHERE r.batch_id = p_batch_id
    ), conv AS (
        SELECT t.*,
               staging.to_ts(t.order_ts_raw)   AS order_ts,
               staging.to_ts(t.updated_at_raw) AS updated_at,
               CASE WHEN staging.is_money(t.shipping_fee_raw) THEN t.shipping_fee_raw::numeric(12, 2) END AS shipping_fee
        FROM typed t
    )
    SELECT c.*,
           row_number() OVER (PARTITION BY c.order_id ORDER BY c.updated_at DESC NULLS LAST, c.raw_id) AS dup_rank,
           md5(concat_ws('|', c.customer_id, c.order_ts, c.channel_code, c.ship_state_code, c.status, c.shipping_fee)) AS row_hash,
           NULL::text AS problem
    FROM conv c;

    -- Foreign-key lookups use LEFT JOINs so every rule is evaluated in one pass.
    UPDATE _in_orders c SET problem = CASE
        WHEN num_nulls(c.order_id, c.customer_id, c.order_ts_raw, c.channel_code, c.ship_state_code,
                       c.status, c.shipping_fee_raw, c.updated_at_raw) > 0
            THEN 'MISSING_REQUIRED_FIELD|missing: ' || concat_ws(', ',
                 CASE WHEN c.order_id IS NULL THEN 'order_id' END,
                 CASE WHEN c.customer_id IS NULL THEN 'customer_id' END,
                 CASE WHEN c.order_ts_raw IS NULL THEN 'order_ts' END,
                 CASE WHEN c.channel_code IS NULL THEN 'channel_code' END,
                 CASE WHEN c.ship_state_code IS NULL THEN 'ship_state_code' END,
                 CASE WHEN c.status IS NULL THEN 'status' END,
                 CASE WHEN c.shipping_fee_raw IS NULL THEN 'shipping_fee' END,
                 CASE WHEN c.updated_at_raw IS NULL THEN 'updated_at' END)
        WHEN c.dup_rank > 1
            THEN 'DUPLICATE|duplicate order_id within batch; newest (then first) occurrence kept'
        WHEN c.shipping_fee IS NULL
            THEN 'MALFORMED_NUMERIC|shipping_fee must look like 1234.56: ' || c.shipping_fee_raw
        WHEN c.order_ts IS NULL
            THEN 'INVALID_DATE|order_ts is not an ISO-8601 timestamp with offset: ' || c.order_ts_raw
        WHEN c.updated_at IS NULL
            THEN 'INVALID_DATE|updated_at is not an ISO-8601 timestamp with offset: ' || c.updated_at_raw
        WHEN c.order_ts > v_extracted_at OR c.updated_at > v_extracted_at
            THEN 'INVALID_DATE|timestamp later than the batch extraction time'
        WHEN (c.order_ts AT TIME ZONE 'Asia/Kolkata')::date NOT BETWEEN v_min_date AND v_max_date
            THEN 'INVALID_DATE|order date outside the supported calendar range'
        WHEN c.updated_at < c.order_ts
            THEN 'BUSINESS_RULE_VIOLATION|updated_at precedes order_ts'
        WHEN c.shipping_fee < 0
            THEN 'NEGATIVE_AMOUNT|shipping_fee must be >= 0'
        WHEN st.status_code IS NULL
            THEN 'UNSUPPORTED_VALUE|unsupported order status: ' || c.status
        WHEN cu.customer_id IS NULL
            THEN 'MISSING_FOREIGN_KEY|unknown customer_id: ' || c.customer_id
        WHEN ch.channel_code IS NULL
            THEN 'MISSING_FOREIGN_KEY|unknown channel_code: ' || c.channel_code
        WHEN rg.state_code IS NULL
            THEN 'MISSING_FOREIGN_KEY|unknown ship_state_code: ' || c.ship_state_code
        WHEN c.order_ts < staging.ist_day_start(cu.registration_date)
            THEN 'BUSINESS_RULE_VIOLATION|order placed before customer registration_date'
        END
    FROM _in_orders x
    LEFT JOIN warehouse.dim_order_status st ON st.status_code = x.status
    LEFT JOIN staging.customers cu ON cu.customer_id = x.customer_id
    LEFT JOIN staging.channels ch  ON ch.channel_code = x.channel_code
    LEFT JOIN staging.regions rg   ON rg.state_code = x.ship_state_code
    WHERE x.raw_id = c.raw_id;

    UPDATE _in_orders i SET problem = CASE
            WHEN i.updated_at = s.updated_at
                THEN 'CONFLICTING_VERSION|same updated_at as the stored version but different content'
            ELSE 'STALE_RECORD|older than the stored version (updated_at ' || s.updated_at || ')'
        END
    FROM staging.orders s
    WHERE s.order_id = i.order_id AND i.problem IS NULL
      AND i.updated_at <= s.updated_at AND i.row_hash <> s.row_hash;

    v_stats.entity := 'orders';
    SELECT count(*), count(*) FILTER (WHERE problem LIKE 'DUPLICATE|%') INTO v_stats.received, v_stats.duplicates FROM _in_orders;
    v_stats.rejected := staging.record_rejects('pg_temp._in_orders', 'orders', 'order_id', p_batch_id, p_run_id);

    WITH up AS (
        INSERT INTO staging.orders AS t
               (order_id, customer_id, order_ts, channel_code, ship_state_code, status, shipping_fee,
                updated_at, last_batch_id, row_hash)
        SELECT order_id, customer_id, order_ts, channel_code, ship_state_code, status, shipping_fee,
               updated_at, p_batch_id, row_hash
        FROM _in_orders WHERE problem IS NULL
        ON CONFLICT (order_id) DO UPDATE
           SET customer_id = EXCLUDED.customer_id, order_ts = EXCLUDED.order_ts,
               channel_code = EXCLUDED.channel_code, ship_state_code = EXCLUDED.ship_state_code,
               status = EXCLUDED.status, shipping_fee = EXCLUDED.shipping_fee,
               updated_at = EXCLUDED.updated_at, last_batch_id = EXCLUDED.last_batch_id,
               row_hash = EXCLUDED.row_hash
         WHERE EXCLUDED.updated_at > t.updated_at AND EXCLUDED.row_hash <> t.row_hash
        RETURNING (xmax = 0) AS is_insert
    )
    SELECT count(*) FILTER (WHERE is_insert), count(*) FILTER (WHERE NOT is_insert) INTO v_stats.inserted, v_stats.updated FROM up;

    v_stats.valid := v_stats.received - v_stats.rejected;
    v_stats.unchanged := v_stats.valid - v_stats.inserted - v_stats.updated;
    RETURN v_stats;
END
$fn$;

-- ----------------------------------------------------------------- order_items
CREATE OR REPLACE FUNCTION staging.stage_order_items(p_batch_id text, p_run_id bigint)
RETURNS staging.load_stats LANGUAGE plpgsql AS
$fn$
DECLARE
    v_extracted_at timestamptz;
    v_stats staging.load_stats;
BEGIN
    SELECT m.extracted_at INTO STRICT v_extracted_at FROM ops.batch_manifest m WHERE m.batch_id = p_batch_id;

    DROP TABLE IF EXISTS pg_temp._in_items;
    CREATE TEMP TABLE _in_items ON COMMIT DROP AS
    WITH typed AS (
        SELECT r.raw_id, r.source_row_number,
               to_jsonb(r) - 'raw_id' - 'batch_id' - 'ingested_at' AS original,
               upper(staging.clean_text(r.order_item_id)) AS order_item_id,
               upper(staging.clean_text(r.order_id))      AS order_id,
               upper(staging.clean_text(r.product_id))    AS product_id,
               staging.clean_text(r.quantity)             AS quantity_raw,
               staging.clean_text(r.unit_price)           AS unit_price_raw,
               staging.clean_text(r.discount_amount)      AS discount_raw,
               staging.clean_text(r.updated_at)           AS updated_at_raw
        FROM raw.order_items r
        WHERE r.batch_id = p_batch_id
    ), conv AS (
        SELECT t.*,
               CASE WHEN staging.is_integer(t.quantity_raw)  THEN t.quantity_raw::integer END       AS quantity,
               CASE WHEN staging.is_money(t.unit_price_raw)  THEN t.unit_price_raw::numeric(12, 2) END AS unit_price,
               CASE WHEN staging.is_money(t.discount_raw)    THEN t.discount_raw::numeric(12, 2) END   AS discount_amount,
               staging.to_ts(t.updated_at_raw) AS updated_at
        FROM typed t
    )
    SELECT c.*,
           row_number() OVER (PARTITION BY c.order_item_id ORDER BY c.updated_at DESC NULLS LAST, c.raw_id) AS dup_rank,
           md5(concat_ws('|', c.order_id, c.product_id, c.quantity, c.unit_price, c.discount_amount)) AS row_hash,
           NULL::text AS problem
    FROM conv c;

    UPDATE _in_items c SET problem = CASE
        WHEN num_nulls(c.order_item_id, c.order_id, c.product_id, c.quantity_raw, c.unit_price_raw,
                       c.discount_raw, c.updated_at_raw) > 0
            THEN 'MISSING_REQUIRED_FIELD|missing: ' || concat_ws(', ',
                 CASE WHEN c.order_item_id IS NULL THEN 'order_item_id' END,
                 CASE WHEN c.order_id IS NULL THEN 'order_id' END,
                 CASE WHEN c.product_id IS NULL THEN 'product_id' END,
                 CASE WHEN c.quantity_raw IS NULL THEN 'quantity' END,
                 CASE WHEN c.unit_price_raw IS NULL THEN 'unit_price' END,
                 CASE WHEN c.discount_raw IS NULL THEN 'discount_amount' END,
                 CASE WHEN c.updated_at_raw IS NULL THEN 'updated_at' END)
        WHEN c.dup_rank > 1
            THEN 'DUPLICATE|duplicate order_item_id within batch; newest (then first) occurrence kept'
        WHEN c.quantity IS NULL
            THEN 'MALFORMED_NUMERIC|quantity must be an integer: ' || c.quantity_raw
        WHEN c.unit_price IS NULL OR c.discount_amount IS NULL
            THEN 'MALFORMED_NUMERIC|unit_price/discount_amount must look like 1234.56: '
                 || c.unit_price_raw || ' / ' || c.discount_raw
        WHEN c.updated_at IS NULL
            THEN 'INVALID_DATE|updated_at is not an ISO-8601 timestamp with offset: ' || c.updated_at_raw
        WHEN c.updated_at > v_extracted_at
            THEN 'INVALID_DATE|updated_at is later than the batch extraction time'
        WHEN c.quantity <= 0 OR c.quantity > 10000
            THEN 'INVALID_QUANTITY|quantity must be between 1 and 10000: ' || c.quantity
        WHEN c.unit_price < 0 OR c.discount_amount < 0
            THEN 'NEGATIVE_AMOUNT|unit_price and discount_amount must be >= 0'
        WHEN c.discount_amount > c.quantity * c.unit_price
            THEN 'BUSINESS_RULE_VIOLATION|discount exceeds gross line value'
        WHEN o.order_id IS NULL
            THEN 'MISSING_FOREIGN_KEY|unknown or quarantined order_id: ' || c.order_id
        WHEN p.product_id IS NULL
            THEN 'MISSING_FOREIGN_KEY|unknown product_id: ' || c.product_id
        WHEN o.order_ts < p.created_at
            THEN 'BUSINESS_RULE_VIOLATION|order placed before the product was created'
        END
    FROM _in_items x
    LEFT JOIN staging.orders o   ON o.order_id = x.order_id
    LEFT JOIN staging.products p ON p.product_id = x.product_id
    WHERE x.raw_id = c.raw_id;

    UPDATE _in_items i SET problem = CASE
            WHEN i.updated_at = s.updated_at
                THEN 'CONFLICTING_VERSION|same updated_at as the stored version but different content'
            ELSE 'STALE_RECORD|older than the stored version (updated_at ' || s.updated_at || ')'
        END
    FROM staging.order_items s
    WHERE s.order_item_id = i.order_item_id AND i.problem IS NULL
      AND i.updated_at <= s.updated_at AND i.row_hash <> s.row_hash;

    v_stats.entity := 'order_items';
    SELECT count(*), count(*) FILTER (WHERE problem LIKE 'DUPLICATE|%') INTO v_stats.received, v_stats.duplicates FROM _in_items;
    v_stats.rejected := staging.record_rejects('pg_temp._in_items', 'order_items', 'order_item_id', p_batch_id, p_run_id);

    WITH up AS (
        INSERT INTO staging.order_items AS t
               (order_item_id, order_id, product_id, quantity, unit_price, discount_amount,
                updated_at, last_batch_id, row_hash)
        SELECT order_item_id, order_id, product_id, quantity, unit_price, discount_amount,
               updated_at, p_batch_id, row_hash
        FROM _in_items WHERE problem IS NULL
        ON CONFLICT (order_item_id) DO UPDATE
           SET order_id = EXCLUDED.order_id, product_id = EXCLUDED.product_id,
               quantity = EXCLUDED.quantity, unit_price = EXCLUDED.unit_price,
               discount_amount = EXCLUDED.discount_amount, updated_at = EXCLUDED.updated_at,
               last_batch_id = EXCLUDED.last_batch_id, row_hash = EXCLUDED.row_hash
         WHERE EXCLUDED.updated_at > t.updated_at AND EXCLUDED.row_hash <> t.row_hash
        RETURNING (xmax = 0) AS is_insert
    )
    SELECT count(*) FILTER (WHERE is_insert), count(*) FILTER (WHERE NOT is_insert) INTO v_stats.inserted, v_stats.updated FROM up;

    v_stats.valid := v_stats.received - v_stats.rejected;
    v_stats.unchanged := v_stats.valid - v_stats.inserted - v_stats.updated;
    RETURN v_stats;
END
$fn$;
