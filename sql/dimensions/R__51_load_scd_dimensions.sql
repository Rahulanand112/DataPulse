-- =============================================================================
-- SCD dimensions: dim_customer and dim_product (Type 1 + Type 2)
-- =============================================================================
-- Algorithm per batch (all set-based, inside the publishing transaction):
--   1. delta     = staged rows touched by this batch (last_batch_id = batch)
--   2. new keys  -> version 1, effective_from = registration (customer) or
--                   created_at (product), effective_to = 9999-12-31, is_current
--   3. SCD1      -> overwrite Type 1 attributes on EVERY version of the key
--   4. SCD2      -> if the Type 2 hash differs from the current version:
--                   close the current version at the change timestamp
--                   (effective_to = updated_at, is_current = false) and insert
--                   version n+1 valid from that same instant (half-open, so the
--                   intervals touch but never overlap)
--   5. re-key    -> facts whose business timestamp falls inside the new version
--                   (only possible for facts loaded before the change was seen)
--                   are re-pointed to it so fact attribution follows order_ts.
-- Out-of-order changes never reach this point: staging quarantines them.

CREATE OR REPLACE FUNCTION warehouse.load_dim_customer(p_batch_id text)
RETURNS staging.load_stats
LANGUAGE plpgsql AS
$fn$
DECLARE
    v_stats staging.load_stats := ROW('dim_customer', 0, 0, 0, 0, 0, 0, 0);
    v_scd1 bigint;
    v_rekeyed bigint;
BEGIN
    DROP TABLE IF EXISTS pg_temp._cust_delta;
    CREATE TEMP TABLE _cust_delta ON COMMIT DROP AS
    SELECT c.*, g.region_name,
           md5(concat_ws('|', c.segment, c.city, c.state_code)) AS scd2_hash
    FROM staging.customers c
    JOIN staging.regions g ON g.state_code = c.state_code
    WHERE c.last_batch_id = p_batch_id;
    SELECT count(*) INTO v_stats.received FROM _cust_delta;

    -- 2. brand-new customers
    INSERT INTO warehouse.dim_customer
           (customer_id, full_name, email, segment, city, state_code, region_name, registration_date,
            effective_from, version, scd2_hash, source_updated_at, batch_id)
    SELECT d.customer_id, d.full_name, d.email, d.segment, d.city, d.state_code, d.region_name,
           d.registration_date, staging.ist_day_start(d.registration_date), 1, d.scd2_hash, d.updated_at, p_batch_id
    FROM _cust_delta d
    WHERE NOT EXISTS (SELECT 1 FROM warehouse.dim_customer x WHERE x.customer_id = d.customer_id);
    GET DIAGNOSTICS v_stats.inserted = ROW_COUNT;

    -- 3. SCD1 corrections across all versions. If registration_date moves earlier,
    --    version 1 is widened so orders on the corrected dates still resolve.
    UPDATE warehouse.dim_customer x
       SET full_name = d.full_name, email = d.email, registration_date = d.registration_date,
           effective_from = CASE WHEN x.version = 1
                                 THEN least(x.effective_from, staging.ist_day_start(d.registration_date))
                                 ELSE x.effective_from END,
           dw_updated_at = now()
      FROM _cust_delta d
     WHERE x.customer_id = d.customer_id
       AND (x.full_name, x.email, x.registration_date) IS DISTINCT FROM (d.full_name, d.email, d.registration_date);
    GET DIAGNOSTICS v_scd1 = ROW_COUNT;

    -- 4. SCD2 changes
    DROP TABLE IF EXISTS pg_temp._cust_changes;
    CREATE TEMP TABLE _cust_changes ON COMMIT DROP AS
    SELECT d.*, x.customer_key AS old_key, x.version AS old_version
    FROM _cust_delta d
    JOIN warehouse.dim_customer x ON x.customer_id = d.customer_id AND x.is_current
    WHERE x.scd2_hash <> d.scd2_hash
      AND d.updated_at > x.effective_from;

    UPDATE warehouse.dim_customer x
       SET effective_to = c.updated_at, is_current = false, dw_updated_at = now()
      FROM _cust_changes c
     WHERE x.customer_key = c.old_key;

    INSERT INTO warehouse.dim_customer
           (customer_id, full_name, email, segment, city, state_code, region_name, registration_date,
            effective_from, version, scd2_hash, source_updated_at, batch_id)
    SELECT c.customer_id, c.full_name, c.email, c.segment, c.city, c.state_code, c.region_name,
           c.registration_date, c.updated_at, c.old_version + 1, c.scd2_hash, c.updated_at, p_batch_id
    FROM _cust_changes c;
    GET DIAGNOSTICS v_stats.updated = ROW_COUNT;

    -- 5. re-key previously published facts that fall inside a newly opened version
    UPDATE warehouse.fact_sales f
       SET customer_key = n.customer_key, dw_updated_at = now()
      FROM _cust_changes c
      JOIN warehouse.dim_customer n
        ON n.customer_id = c.customer_id AND n.version = c.old_version + 1
     WHERE f.customer_key = c.old_key
       AND f.order_ts >= n.effective_from;
    GET DIAGNOSTICS v_rekeyed = ROW_COUNT;

    v_stats.valid := v_stats.received;
    v_stats.duplicates := 0;
    v_stats.rejected := 0;
    -- 'updated' = new SCD2 versions; SCD1-only corrections are reported in unchanged's place via RAISE.
    v_stats.unchanged := greatest(v_stats.received - v_stats.inserted - v_stats.updated, 0);
    RAISE DEBUG 'dim_customer: scd1 rows=%, facts re-keyed=%', v_scd1, v_rekeyed;
    RETURN v_stats;
END
$fn$;


CREATE OR REPLACE FUNCTION warehouse.load_dim_product(p_batch_id text)
RETURNS staging.load_stats
LANGUAGE plpgsql AS
$fn$
DECLARE
    v_stats staging.load_stats := ROW('dim_product', 0, 0, 0, 0, 0, 0, 0);
    v_scd1 bigint;
    v_rekeyed bigint;
BEGIN
    DROP TABLE IF EXISTS pg_temp._prod_delta;
    CREATE TEMP TABLE _prod_delta ON COMMIT DROP AS
    SELECT p.*,
           k.category_name, k.department_name, k.category_path,
           sp.supplier_name, sp.country AS supplier_country,
           md5(concat_ws('|', p.list_price, p.unit_cost, p.category_id, p.supplier_id)) AS scd2_hash
    FROM staging.products p
    JOIN warehouse.dim_category k ON k.category_id = p.category_id
    JOIN staging.suppliers sp     ON sp.supplier_id = p.supplier_id
    WHERE p.last_batch_id = p_batch_id;
    SELECT count(*) INTO v_stats.received FROM _prod_delta;

    INSERT INTO warehouse.dim_product
           (product_id, product_name, category_id, category_name, department_name, category_path,
            supplier_id, supplier_name, supplier_country, unit_cost, list_price,
            effective_from, version, scd2_hash, source_updated_at, batch_id)
    SELECT d.product_id, d.product_name, d.category_id, d.category_name, d.department_name, d.category_path,
           d.supplier_id, d.supplier_name, d.supplier_country, d.unit_cost, d.list_price,
           d.created_at, 1, d.scd2_hash, d.updated_at, p_batch_id
    FROM _prod_delta d
    WHERE NOT EXISTS (SELECT 1 FROM warehouse.dim_product x WHERE x.product_id = d.product_id);
    GET DIAGNOSTICS v_stats.inserted = ROW_COUNT;

    -- SCD1: product_name corrections on every version.
    UPDATE warehouse.dim_product x
       SET product_name = d.product_name, dw_updated_at = now()
      FROM _prod_delta d
     WHERE x.product_id = d.product_id AND x.product_name IS DISTINCT FROM d.product_name;
    GET DIAGNOSTICS v_scd1 = ROW_COUNT;

    -- SCD1 propagation of descriptive names owned by other entities (category
    -- renamed/re-parented, supplier renamed): applies to every product version.
    UPDATE warehouse.dim_product x
       SET category_name = k.category_name, department_name = k.department_name,
           category_path = k.category_path, supplier_name = sp.supplier_name,
           supplier_country = sp.country, dw_updated_at = now()
      FROM warehouse.dim_category k, staging.suppliers sp
     WHERE k.category_id = x.category_id AND sp.supplier_id = x.supplier_id
       AND (x.category_name, x.department_name, x.category_path, x.supplier_name, x.supplier_country)
           IS DISTINCT FROM (k.category_name, k.department_name, k.category_path, sp.supplier_name, sp.country);

    DROP TABLE IF EXISTS pg_temp._prod_changes;
    CREATE TEMP TABLE _prod_changes ON COMMIT DROP AS
    SELECT d.*, x.product_key AS old_key, x.version AS old_version
    FROM _prod_delta d
    JOIN warehouse.dim_product x ON x.product_id = d.product_id AND x.is_current
    WHERE x.scd2_hash <> d.scd2_hash
      AND d.updated_at > x.effective_from;

    UPDATE warehouse.dim_product x
       SET effective_to = c.updated_at, is_current = false, dw_updated_at = now()
      FROM _prod_changes c
     WHERE x.product_key = c.old_key;

    INSERT INTO warehouse.dim_product
           (product_id, product_name, category_id, category_name, department_name, category_path,
            supplier_id, supplier_name, supplier_country, unit_cost, list_price,
            effective_from, version, scd2_hash, source_updated_at, batch_id)
    SELECT c.product_id, c.product_name, c.category_id, c.category_name, c.department_name, c.category_path,
           c.supplier_id, c.supplier_name, c.supplier_country, c.unit_cost, c.list_price,
           c.updated_at, c.old_version + 1, c.scd2_hash, c.updated_at, p_batch_id
    FROM _prod_changes c;
    GET DIAGNOSTICS v_stats.updated = ROW_COUNT;

    -- Re-key facts that belong to the new version and restate their historical cost.
    UPDATE warehouse.fact_sales f
       SET product_key = n.product_key,
           unit_cost = n.unit_cost,
           cogs_amount = f.quantity * n.unit_cost,
           gross_profit_amount = f.net_sales_amount - f.quantity * n.unit_cost,
           dw_updated_at = now()
      FROM _prod_changes c
      JOIN warehouse.dim_product n
        ON n.product_id = c.product_id AND n.version = c.old_version + 1
     WHERE f.product_key = c.old_key
       AND f.order_ts >= n.effective_from;
    GET DIAGNOSTICS v_rekeyed = ROW_COUNT;

    v_stats.valid := v_stats.received;
    v_stats.duplicates := 0;
    v_stats.rejected := 0;
    v_stats.unchanged := greatest(v_stats.received - v_stats.inserted - v_stats.updated, 0);
    RAISE DEBUG 'dim_product: scd1 rows=%, facts re-keyed=%', v_scd1, v_rekeyed;
    RETURN v_stats;
END
$fn$;
