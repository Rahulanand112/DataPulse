-- =============================================================================
-- Staging of SCD-managed master data: customers and products
-- =============================================================================
-- Late-arriving dimension policy: a change whose updated_at is OLDER than (or
-- equal to) the version already stored, but with different content, would have
-- to be inserted into the middle of existing SCD2 history and re-point facts
-- that were already published. That is not supported automatically: the row is
-- quarantined in ops.rejected_record with category LATE_ARRIVING_CHANGE (or
-- CONFLICTING_VERSION for an equal timestamp) for manual review. Identical
-- content is treated as an idempotent re-delivery.

-- ------------------------------------------------------------------- customers
CREATE OR REPLACE FUNCTION staging.stage_customers(p_batch_id text, p_run_id bigint)
RETURNS staging.load_stats LANGUAGE plpgsql AS
$fn$
DECLARE
    v_extracted_at timestamptz;
    v_stats staging.load_stats;
BEGIN
    SELECT m.extracted_at INTO STRICT v_extracted_at FROM ops.batch_manifest m WHERE m.batch_id = p_batch_id;

    DROP TABLE IF EXISTS pg_temp._in_customers;
    CREATE TEMP TABLE _in_customers ON COMMIT DROP AS
    WITH typed AS (
        SELECT r.raw_id, r.source_row_number,
               to_jsonb(r) - 'raw_id' - 'batch_id' - 'ingested_at' AS original,
               upper(staging.clean_text(r.customer_id))  AS customer_id,
               staging.clean_text(r.full_name)           AS full_name,
               lower(staging.clean_text(r.email))        AS email,
               initcap(staging.clean_text(r.segment))    AS segment,
               initcap(staging.clean_text(r.city))       AS city,
               upper(staging.clean_text(r.state_code))   AS state_code,
               staging.clean_text(r.registration_date)   AS registration_date_raw,
               staging.clean_text(r.updated_at)          AS updated_at_raw
        FROM raw.customers r
        WHERE r.batch_id = p_batch_id
    ), conv AS (
        SELECT t.*,
               staging.to_date(t.registration_date_raw) AS registration_date,
               staging.to_ts(t.updated_at_raw)          AS updated_at
        FROM typed t
    )
    SELECT c.*,
           row_number() OVER (PARTITION BY c.customer_id ORDER BY c.updated_at DESC NULLS LAST, c.raw_id) AS dup_rank,
           md5(concat_ws('|', c.full_name, c.email, c.segment, c.city, c.state_code, c.registration_date)) AS row_hash,
           NULL::text AS problem
    FROM conv c;

    UPDATE _in_customers c SET problem = CASE
        WHEN num_nulls(c.customer_id, c.full_name, c.email, c.segment, c.city, c.state_code,
                       c.registration_date_raw, c.updated_at_raw) > 0
            THEN 'MISSING_REQUIRED_FIELD|missing: ' || concat_ws(', ',
                 CASE WHEN c.customer_id IS NULL THEN 'customer_id' END,
                 CASE WHEN c.full_name IS NULL THEN 'full_name' END,
                 CASE WHEN c.email IS NULL THEN 'email' END,
                 CASE WHEN c.segment IS NULL THEN 'segment' END,
                 CASE WHEN c.city IS NULL THEN 'city' END,
                 CASE WHEN c.state_code IS NULL THEN 'state_code' END,
                 CASE WHEN c.registration_date_raw IS NULL THEN 'registration_date' END,
                 CASE WHEN c.updated_at_raw IS NULL THEN 'updated_at' END)
        WHEN c.dup_rank > 1
            THEN 'DUPLICATE|duplicate customer_id within batch; newest (then first) occurrence kept'
        WHEN c.registration_date IS NULL
            THEN 'INVALID_DATE|registration_date is not a valid ISO date: ' || c.registration_date_raw
        WHEN c.updated_at IS NULL
            THEN 'INVALID_DATE|updated_at is not an ISO-8601 timestamp with offset: ' || c.updated_at_raw
        WHEN c.updated_at > v_extracted_at
            THEN 'INVALID_DATE|updated_at is later than the batch extraction time'
        WHEN staging.ist_day_start(c.registration_date) > c.updated_at
            THEN 'INVALID_DATE|registration_date is after updated_at'
        WHEN c.segment NOT IN ('Standard', 'Premium', 'Business')
            THEN 'UNSUPPORTED_VALUE|unsupported customer segment: ' || c.segment
        WHEN c.email !~ '^[^@[:space:]]+@[^@[:space:]]+\.[a-z]{2,}$'
            THEN 'INVALID_FORMAT|malformed email address'
        WHEN NOT EXISTS (SELECT 1 FROM staging.regions g WHERE g.state_code = c.state_code)
            THEN 'MISSING_FOREIGN_KEY|unknown state_code: ' || c.state_code
        END;

    -- Out-of-order versions (see policy above).
    UPDATE _in_customers i SET problem = CASE
            WHEN i.updated_at = s.updated_at
                THEN 'CONFLICTING_VERSION|same updated_at as the stored version but different content'
            ELSE 'LATE_ARRIVING_CHANGE|change dated ' || i.updated_at || ' is older than stored version dated '
                 || s.updated_at || '; quarantined (inserting into closed SCD2 history is not supported)'
        END
    FROM staging.customers s
    WHERE s.customer_id = i.customer_id AND i.problem IS NULL
      AND i.updated_at <= s.updated_at AND i.row_hash <> s.row_hash;

    v_stats.entity := 'customers';
    SELECT count(*), count(*) FILTER (WHERE problem LIKE 'DUPLICATE|%') INTO v_stats.received, v_stats.duplicates FROM _in_customers;
    v_stats.rejected := staging.record_rejects('pg_temp._in_customers', 'customers', 'customer_id', p_batch_id, p_run_id);

    WITH up AS (
        INSERT INTO staging.customers AS t
               (customer_id, full_name, email, segment, city, state_code, registration_date,
                updated_at, last_batch_id, row_hash)
        SELECT customer_id, full_name, email, segment, city, state_code, registration_date,
               updated_at, p_batch_id, row_hash
        FROM _in_customers WHERE problem IS NULL
        ON CONFLICT (customer_id) DO UPDATE
           SET full_name = EXCLUDED.full_name, email = EXCLUDED.email, segment = EXCLUDED.segment,
               city = EXCLUDED.city, state_code = EXCLUDED.state_code,
               registration_date = EXCLUDED.registration_date, updated_at = EXCLUDED.updated_at,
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

-- -------------------------------------------------------------------- products
CREATE OR REPLACE FUNCTION staging.stage_products(p_batch_id text, p_run_id bigint)
RETURNS staging.load_stats LANGUAGE plpgsql AS
$fn$
DECLARE
    v_extracted_at timestamptz;
    v_stats staging.load_stats;
BEGIN
    SELECT m.extracted_at INTO STRICT v_extracted_at FROM ops.batch_manifest m WHERE m.batch_id = p_batch_id;

    DROP TABLE IF EXISTS pg_temp._in_products;
    CREATE TEMP TABLE _in_products ON COMMIT DROP AS
    WITH typed AS (
        SELECT r.raw_id, r.source_row_number,
               to_jsonb(r) - 'raw_id' - 'batch_id' - 'ingested_at' AS original,
               upper(staging.clean_text(r.product_id))   AS product_id,
               staging.clean_text(r.product_name)        AS product_name,
               upper(staging.clean_text(r.category_id))  AS category_id,
               upper(staging.clean_text(r.supplier_id))  AS supplier_id,
               staging.clean_text(r.unit_cost)           AS unit_cost_raw,
               staging.clean_text(r.list_price)          AS list_price_raw,
               staging.clean_text(r.created_at)          AS created_at_raw,
               staging.clean_text(r.updated_at)          AS updated_at_raw
        FROM raw.products r
        WHERE r.batch_id = p_batch_id
    ), conv AS (
        SELECT t.*,
               CASE WHEN staging.is_money(t.unit_cost_raw)  THEN t.unit_cost_raw::numeric(12, 2)  END AS unit_cost,
               CASE WHEN staging.is_money(t.list_price_raw) THEN t.list_price_raw::numeric(12, 2) END AS list_price,
               staging.to_ts(t.created_at_raw) AS created_at,
               staging.to_ts(t.updated_at_raw) AS updated_at
        FROM typed t
    )
    SELECT c.*,
           row_number() OVER (PARTITION BY c.product_id ORDER BY c.updated_at DESC NULLS LAST, c.raw_id) AS dup_rank,
           md5(concat_ws('|', c.product_name, c.category_id, c.supplier_id, c.unit_cost, c.list_price, c.created_at)) AS row_hash,
           NULL::text AS problem
    FROM conv c;

    UPDATE _in_products c SET problem = CASE
        WHEN num_nulls(c.product_id, c.product_name, c.category_id, c.supplier_id, c.unit_cost_raw,
                       c.list_price_raw, c.created_at_raw, c.updated_at_raw) > 0
            THEN 'MISSING_REQUIRED_FIELD|a required product attribute is empty'
        WHEN c.dup_rank > 1
            THEN 'DUPLICATE|duplicate product_id within batch; newest (then first) occurrence kept'
        WHEN c.unit_cost IS NULL OR c.list_price IS NULL
            THEN 'MALFORMED_NUMERIC|unit_cost/list_price must look like 1234.56: '
                 || coalesce(c.unit_cost_raw, '') || ' / ' || coalesce(c.list_price_raw, '')
        WHEN c.created_at IS NULL OR c.updated_at IS NULL
            THEN 'INVALID_DATE|created_at/updated_at must be ISO-8601 timestamps with offset'
        WHEN c.updated_at > v_extracted_at OR c.created_at > c.updated_at
            THEN 'INVALID_DATE|timestamps out of order or after extraction time'
        WHEN c.unit_cost < 0 OR c.list_price < 0
            THEN 'NEGATIVE_AMOUNT|unit_cost and list_price must be >= 0'
        WHEN NOT EXISTS (SELECT 1 FROM staging.categories k WHERE k.category_id = c.category_id)
            THEN 'MISSING_FOREIGN_KEY|unknown category_id: ' || c.category_id
        WHEN NOT EXISTS (SELECT 1 FROM staging.suppliers p WHERE p.supplier_id = c.supplier_id)
            THEN 'MISSING_FOREIGN_KEY|unknown supplier_id: ' || c.supplier_id
        END;

    UPDATE _in_products i SET problem = CASE
            WHEN i.updated_at = s.updated_at
                THEN 'CONFLICTING_VERSION|same updated_at as the stored version but different content'
            ELSE 'LATE_ARRIVING_CHANGE|change dated ' || i.updated_at || ' is older than stored version dated '
                 || s.updated_at || '; quarantined (inserting into closed SCD2 history is not supported)'
        END
    FROM staging.products s
    WHERE s.product_id = i.product_id AND i.problem IS NULL
      AND i.updated_at <= s.updated_at AND i.row_hash <> s.row_hash;

    v_stats.entity := 'products';
    SELECT count(*), count(*) FILTER (WHERE problem LIKE 'DUPLICATE|%') INTO v_stats.received, v_stats.duplicates FROM _in_products;
    v_stats.rejected := staging.record_rejects('pg_temp._in_products', 'products', 'product_id', p_batch_id, p_run_id);

    WITH up AS (
        INSERT INTO staging.products AS t
               (product_id, product_name, category_id, supplier_id, unit_cost, list_price, created_at,
                updated_at, last_batch_id, row_hash)
        SELECT product_id, product_name, category_id, supplier_id, unit_cost, list_price, created_at,
               updated_at, p_batch_id, row_hash
        FROM _in_products WHERE problem IS NULL
        ON CONFLICT (product_id) DO UPDATE
           SET product_name = EXCLUDED.product_name, category_id = EXCLUDED.category_id,
               supplier_id = EXCLUDED.supplier_id, unit_cost = EXCLUDED.unit_cost,
               list_price = EXCLUDED.list_price, created_at = EXCLUDED.created_at,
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
