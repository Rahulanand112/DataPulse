-- =============================================================================
-- Staging of reference entities: regions, channels, categories, suppliers
-- =============================================================================
-- Pattern shared by every staging function:
--   1. Type and clean the batch's raw rows into a temp table.
--   2. Classify each row: first failing rule wins -> problem = 'CATEGORY|reason'.
--      In-batch duplicates (same business key) are ranked by updated_at DESC,
--      raw_id ASC; only rank 1 can be accepted.
--   3. Compare with the stored latest version: older-or-equal versions with
--      different content are STALE_RECORD / CONFLICTING_VERSION; identical
--      content is an unchanged re-delivery (accepted, no write).
--   4. Write rejects to ops.rejected_record and UPSERT the accepted rows.
-- Returns staging.load_stats (received = valid + rejected).

-- --------------------------------------------------------------------- regions
CREATE OR REPLACE FUNCTION staging.stage_regions(p_batch_id text, p_run_id bigint)
RETURNS staging.load_stats LANGUAGE plpgsql AS
$fn$
DECLARE
    v_extracted_at timestamptz;
    v_stats staging.load_stats;
BEGIN
    SELECT m.extracted_at INTO STRICT v_extracted_at FROM ops.batch_manifest m WHERE m.batch_id = p_batch_id;

    DROP TABLE IF EXISTS pg_temp._in_regions;
    CREATE TEMP TABLE _in_regions ON COMMIT DROP AS
    WITH typed AS (
        SELECT r.raw_id, r.source_row_number,
               to_jsonb(r) - 'raw_id' - 'batch_id' - 'ingested_at' AS original,
               upper(staging.clean_text(r.state_code))   AS state_code,
               initcap(staging.clean_text(r.state_name)) AS state_name,
               initcap(staging.clean_text(r.region_name)) AS region_name,
               initcap(staging.clean_text(r.country))    AS country,
               staging.clean_text(r.updated_at)          AS updated_at_raw,
               staging.to_ts(staging.clean_text(r.updated_at)) AS updated_at
        FROM raw.regions r
        WHERE r.batch_id = p_batch_id
    )
    SELECT t.*,
           row_number() OVER (PARTITION BY t.state_code ORDER BY t.updated_at DESC NULLS LAST, t.raw_id) AS dup_rank,
           md5(concat_ws('|', t.state_name, t.region_name, t.country)) AS row_hash,
           NULL::text AS problem
    FROM typed t;

    UPDATE _in_regions c SET problem = CASE
        WHEN num_nulls(c.state_code, c.state_name, c.region_name, c.country, c.updated_at_raw) > 0
            THEN 'MISSING_REQUIRED_FIELD|a required region attribute is empty'
        WHEN c.dup_rank > 1 THEN 'DUPLICATE|duplicate state_code within batch'
        WHEN c.updated_at IS NULL OR c.updated_at > v_extracted_at
            THEN 'INVALID_DATE|updated_at missing offset, unparseable or after extraction time'
        END;

    UPDATE _in_regions i SET problem = CASE WHEN i.updated_at = s.updated_at
            THEN 'CONFLICTING_VERSION|same updated_at as stored version, different content'
            ELSE 'STALE_RECORD|older than the stored version' END
    FROM staging.regions s
    WHERE s.state_code = i.state_code AND i.problem IS NULL
      AND i.updated_at <= s.updated_at AND i.row_hash <> s.row_hash;

    v_stats.entity := 'regions';
    SELECT count(*), count(*) FILTER (WHERE problem LIKE 'DUPLICATE|%') INTO v_stats.received, v_stats.duplicates FROM _in_regions;
    v_stats.rejected := staging.record_rejects('pg_temp._in_regions', 'regions', 'state_code', p_batch_id, p_run_id);

    WITH up AS (
        INSERT INTO staging.regions AS t (state_code, state_name, region_name, country, updated_at, last_batch_id, row_hash)
        SELECT state_code, state_name, region_name, country, updated_at, p_batch_id, row_hash
        FROM _in_regions WHERE problem IS NULL
        ON CONFLICT (state_code) DO UPDATE
           SET state_name = EXCLUDED.state_name, region_name = EXCLUDED.region_name, country = EXCLUDED.country,
               updated_at = EXCLUDED.updated_at, last_batch_id = EXCLUDED.last_batch_id, row_hash = EXCLUDED.row_hash
         WHERE EXCLUDED.updated_at > t.updated_at AND EXCLUDED.row_hash <> t.row_hash
        RETURNING (xmax = 0) AS is_insert
    )
    SELECT count(*) FILTER (WHERE is_insert), count(*) FILTER (WHERE NOT is_insert) INTO v_stats.inserted, v_stats.updated FROM up;

    v_stats.valid := v_stats.received - v_stats.rejected;
    v_stats.unchanged := v_stats.valid - v_stats.inserted - v_stats.updated;
    RETURN v_stats;
END
$fn$;

-- -------------------------------------------------------------------- channels
CREATE OR REPLACE FUNCTION staging.stage_channels(p_batch_id text, p_run_id bigint)
RETURNS staging.load_stats LANGUAGE plpgsql AS
$fn$
DECLARE
    v_extracted_at timestamptz;
    v_stats staging.load_stats;
BEGIN
    SELECT m.extracted_at INTO STRICT v_extracted_at FROM ops.batch_manifest m WHERE m.batch_id = p_batch_id;

    DROP TABLE IF EXISTS pg_temp._in_channels;
    CREATE TEMP TABLE _in_channels ON COMMIT DROP AS
    WITH typed AS (
        SELECT r.raw_id, r.source_row_number,
               to_jsonb(r) - 'raw_id' - 'batch_id' - 'ingested_at' AS original,
               upper(staging.clean_text(r.channel_code))     AS channel_code,
               staging.clean_text(r.channel_name)            AS channel_name,
               initcap(staging.clean_text(r.channel_category)) AS channel_category,
               staging.clean_text(r.updated_at)              AS updated_at_raw,
               staging.to_ts(staging.clean_text(r.updated_at)) AS updated_at
        FROM raw.channels r
        WHERE r.batch_id = p_batch_id
    )
    SELECT t.*,
           row_number() OVER (PARTITION BY t.channel_code ORDER BY t.updated_at DESC NULLS LAST, t.raw_id) AS dup_rank,
           md5(concat_ws('|', t.channel_name, t.channel_category)) AS row_hash,
           NULL::text AS problem
    FROM typed t;

    UPDATE _in_channels c SET problem = CASE
        WHEN num_nulls(c.channel_code, c.channel_name, c.channel_category, c.updated_at_raw) > 0
            THEN 'MISSING_REQUIRED_FIELD|a required channel attribute is empty'
        WHEN c.dup_rank > 1 THEN 'DUPLICATE|duplicate channel_code within batch'
        WHEN c.updated_at IS NULL OR c.updated_at > v_extracted_at
            THEN 'INVALID_DATE|updated_at missing offset, unparseable or after extraction time'
        WHEN c.channel_category NOT IN ('Online', 'Marketplace', 'Offline')
            THEN 'UNSUPPORTED_VALUE|unsupported channel_category: ' || c.channel_category
        END;

    UPDATE _in_channels i SET problem = CASE WHEN i.updated_at = s.updated_at
            THEN 'CONFLICTING_VERSION|same updated_at as stored version, different content'
            ELSE 'STALE_RECORD|older than the stored version' END
    FROM staging.channels s
    WHERE s.channel_code = i.channel_code AND i.problem IS NULL
      AND i.updated_at <= s.updated_at AND i.row_hash <> s.row_hash;

    v_stats.entity := 'channels';
    SELECT count(*), count(*) FILTER (WHERE problem LIKE 'DUPLICATE|%') INTO v_stats.received, v_stats.duplicates FROM _in_channels;
    v_stats.rejected := staging.record_rejects('pg_temp._in_channels', 'channels', 'channel_code', p_batch_id, p_run_id);

    WITH up AS (
        INSERT INTO staging.channels AS t (channel_code, channel_name, channel_category, updated_at, last_batch_id, row_hash)
        SELECT channel_code, channel_name, channel_category, updated_at, p_batch_id, row_hash
        FROM _in_channels WHERE problem IS NULL
        ON CONFLICT (channel_code) DO UPDATE
           SET channel_name = EXCLUDED.channel_name, channel_category = EXCLUDED.channel_category,
               updated_at = EXCLUDED.updated_at, last_batch_id = EXCLUDED.last_batch_id, row_hash = EXCLUDED.row_hash
         WHERE EXCLUDED.updated_at > t.updated_at AND EXCLUDED.row_hash <> t.row_hash
        RETURNING (xmax = 0) AS is_insert
    )
    SELECT count(*) FILTER (WHERE is_insert), count(*) FILTER (WHERE NOT is_insert) INTO v_stats.inserted, v_stats.updated FROM up;

    v_stats.valid := v_stats.received - v_stats.rejected;
    v_stats.unchanged := v_stats.valid - v_stats.inserted - v_stats.updated;
    RETURN v_stats;
END
$fn$;

-- ------------------------------------------------------------------ categories
CREATE OR REPLACE FUNCTION staging.stage_categories(p_batch_id text, p_run_id bigint)
RETURNS staging.load_stats LANGUAGE plpgsql AS
$fn$
DECLARE
    v_extracted_at timestamptz;
    v_stats staging.load_stats;
BEGIN
    SELECT m.extracted_at INTO STRICT v_extracted_at FROM ops.batch_manifest m WHERE m.batch_id = p_batch_id;

    DROP TABLE IF EXISTS pg_temp._in_categories;
    CREATE TEMP TABLE _in_categories ON COMMIT DROP AS
    WITH typed AS (
        SELECT r.raw_id, r.source_row_number,
               to_jsonb(r) - 'raw_id' - 'batch_id' - 'ingested_at' AS original,
               upper(staging.clean_text(r.category_id))        AS category_id,
               staging.clean_text(r.category_name)             AS category_name,
               upper(staging.clean_text(r.parent_category_id)) AS parent_category_id,
               staging.clean_text(r.updated_at)                AS updated_at_raw,
               staging.to_ts(staging.clean_text(r.updated_at)) AS updated_at
        FROM raw.categories r
        WHERE r.batch_id = p_batch_id
    )
    SELECT t.*,
           row_number() OVER (PARTITION BY t.category_id ORDER BY t.updated_at DESC NULLS LAST, t.raw_id) AS dup_rank,
           md5(concat_ws('|', t.category_name, coalesce(t.parent_category_id, '<root>'))) AS row_hash,
           NULL::text AS problem
    FROM typed t;

    UPDATE _in_categories c SET problem = CASE
        WHEN num_nulls(c.category_id, c.category_name, c.updated_at_raw) > 0
            THEN 'MISSING_REQUIRED_FIELD|a required category attribute is empty'
        WHEN c.dup_rank > 1 THEN 'DUPLICATE|duplicate category_id within batch'
        WHEN c.updated_at IS NULL OR c.updated_at > v_extracted_at
            THEN 'INVALID_DATE|updated_at missing offset, unparseable or after extraction time'
        WHEN c.parent_category_id = c.category_id
            THEN 'BUSINESS_RULE_VIOLATION|category cannot be its own parent'
        WHEN c.parent_category_id IS NOT NULL
             AND NOT EXISTS (SELECT 1 FROM staging.categories p WHERE p.category_id = c.parent_category_id)
             AND NOT EXISTS (SELECT 1 FROM _in_categories p
                             WHERE p.category_id = c.parent_category_id AND p.dup_rank = 1)
            THEN 'MISSING_FOREIGN_KEY|unknown parent_category_id: ' || c.parent_category_id
        END;

    UPDATE _in_categories i SET problem = CASE WHEN i.updated_at = s.updated_at
            THEN 'CONFLICTING_VERSION|same updated_at as stored version, different content'
            ELSE 'STALE_RECORD|older than the stored version' END
    FROM staging.categories s
    WHERE s.category_id = i.category_id AND i.problem IS NULL
      AND i.updated_at <= s.updated_at AND i.row_hash <> s.row_hash;

    v_stats.entity := 'categories';
    SELECT count(*), count(*) FILTER (WHERE problem LIKE 'DUPLICATE|%') INTO v_stats.received, v_stats.duplicates FROM _in_categories;
    v_stats.rejected := staging.record_rejects('pg_temp._in_categories', 'categories', 'category_id', p_batch_id, p_run_id);

    WITH up AS (
        INSERT INTO staging.categories AS t (category_id, category_name, parent_category_id, updated_at, last_batch_id, row_hash)
        SELECT category_id, category_name, parent_category_id, updated_at, p_batch_id, row_hash
        FROM _in_categories WHERE problem IS NULL
        ON CONFLICT (category_id) DO UPDATE
           SET category_name = EXCLUDED.category_name, parent_category_id = EXCLUDED.parent_category_id,
               updated_at = EXCLUDED.updated_at, last_batch_id = EXCLUDED.last_batch_id, row_hash = EXCLUDED.row_hash
         WHERE EXCLUDED.updated_at > t.updated_at AND EXCLUDED.row_hash <> t.row_hash
        RETURNING (xmax = 0) AS is_insert
    )
    SELECT count(*) FILTER (WHERE is_insert), count(*) FILTER (WHERE NOT is_insert) INTO v_stats.inserted, v_stats.updated FROM up;

    v_stats.valid := v_stats.received - v_stats.rejected;
    v_stats.unchanged := v_stats.valid - v_stats.inserted - v_stats.updated;
    RETURN v_stats;
END
$fn$;

-- ------------------------------------------------------------------- suppliers
CREATE OR REPLACE FUNCTION staging.stage_suppliers(p_batch_id text, p_run_id bigint)
RETURNS staging.load_stats LANGUAGE plpgsql AS
$fn$
DECLARE
    v_extracted_at timestamptz;
    v_stats staging.load_stats;
BEGIN
    SELECT m.extracted_at INTO STRICT v_extracted_at FROM ops.batch_manifest m WHERE m.batch_id = p_batch_id;

    DROP TABLE IF EXISTS pg_temp._in_suppliers;
    CREATE TEMP TABLE _in_suppliers ON COMMIT DROP AS
    WITH typed AS (
        SELECT r.raw_id, r.source_row_number,
               to_jsonb(r) - 'raw_id' - 'batch_id' - 'ingested_at' AS original,
               upper(staging.clean_text(r.supplier_id))  AS supplier_id,
               staging.clean_text(r.supplier_name)       AS supplier_name,
               initcap(staging.clean_text(r.country))    AS country,
               staging.clean_text(r.updated_at)          AS updated_at_raw,
               staging.to_ts(staging.clean_text(r.updated_at)) AS updated_at
        FROM raw.suppliers r
        WHERE r.batch_id = p_batch_id
    )
    SELECT t.*,
           row_number() OVER (PARTITION BY t.supplier_id ORDER BY t.updated_at DESC NULLS LAST, t.raw_id) AS dup_rank,
           md5(concat_ws('|', t.supplier_name, t.country)) AS row_hash,
           NULL::text AS problem
    FROM typed t;

    UPDATE _in_suppliers c SET problem = CASE
        WHEN num_nulls(c.supplier_id, c.supplier_name, c.country, c.updated_at_raw) > 0
            THEN 'MISSING_REQUIRED_FIELD|a required supplier attribute is empty'
        WHEN c.dup_rank > 1 THEN 'DUPLICATE|duplicate supplier_id within batch'
        WHEN c.updated_at IS NULL OR c.updated_at > v_extracted_at
            THEN 'INVALID_DATE|updated_at missing offset, unparseable or after extraction time'
        END;

    UPDATE _in_suppliers i SET problem = CASE WHEN i.updated_at = s.updated_at
            THEN 'CONFLICTING_VERSION|same updated_at as stored version, different content'
            ELSE 'STALE_RECORD|older than the stored version' END
    FROM staging.suppliers s
    WHERE s.supplier_id = i.supplier_id AND i.problem IS NULL
      AND i.updated_at <= s.updated_at AND i.row_hash <> s.row_hash;

    v_stats.entity := 'suppliers';
    SELECT count(*), count(*) FILTER (WHERE problem LIKE 'DUPLICATE|%') INTO v_stats.received, v_stats.duplicates FROM _in_suppliers;
    v_stats.rejected := staging.record_rejects('pg_temp._in_suppliers', 'suppliers', 'supplier_id', p_batch_id, p_run_id);

    WITH up AS (
        INSERT INTO staging.suppliers AS t (supplier_id, supplier_name, country, updated_at, last_batch_id, row_hash)
        SELECT supplier_id, supplier_name, country, updated_at, p_batch_id, row_hash
        FROM _in_suppliers WHERE problem IS NULL
        ON CONFLICT (supplier_id) DO UPDATE
           SET supplier_name = EXCLUDED.supplier_name, country = EXCLUDED.country,
               updated_at = EXCLUDED.updated_at, last_batch_id = EXCLUDED.last_batch_id, row_hash = EXCLUDED.row_hash
         WHERE EXCLUDED.updated_at > t.updated_at AND EXCLUDED.row_hash <> t.row_hash
        RETURNING (xmax = 0) AS is_insert
    )
    SELECT count(*) FILTER (WHERE is_insert), count(*) FILTER (WHERE NOT is_insert) INTO v_stats.inserted, v_stats.updated FROM up;

    v_stats.valid := v_stats.received - v_stats.rejected;
    v_stats.unchanged := v_stats.valid - v_stats.inserted - v_stats.updated;
    RETURN v_stats;
END
$fn$;
