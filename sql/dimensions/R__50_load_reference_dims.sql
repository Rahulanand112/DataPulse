-- =============================================================================
-- Reference dimensions (SCD Type 1): region, channel, category hierarchy
-- =============================================================================

CREATE OR REPLACE FUNCTION warehouse.load_reference_dims(p_batch_id text)
RETURNS SETOF staging.load_stats
LANGUAGE plpgsql AS
$fn$
DECLARE
    v_stats staging.load_stats;
BEGIN
    -- ---------------------------------------------------------- dim_region (SCD1 upsert)
    v_stats := ROW('dim_region', 0, 0, 0, 0, 0, 0, 0);
    WITH src AS (SELECT * FROM staging.regions WHERE last_batch_id = p_batch_id),
    up AS (
        INSERT INTO warehouse.dim_region AS d (state_code, state_name, region_name, country)
        SELECT state_code, state_name, region_name, country FROM src
        ON CONFLICT (state_code) DO UPDATE
           SET state_name = EXCLUDED.state_name, region_name = EXCLUDED.region_name,
               country = EXCLUDED.country, dw_updated_at = now()
         WHERE (d.state_name, d.region_name, d.country)
               IS DISTINCT FROM (EXCLUDED.state_name, EXCLUDED.region_name, EXCLUDED.country)
        RETURNING (xmax = 0) AS is_insert
    )
    SELECT (SELECT count(*) FROM src), count(*) FILTER (WHERE is_insert), count(*) FILTER (WHERE NOT is_insert)
      INTO v_stats.received, v_stats.inserted, v_stats.updated FROM up;
    v_stats.valid := v_stats.received; v_stats.unchanged := v_stats.received - v_stats.inserted - v_stats.updated;
    RETURN NEXT v_stats;

    -- --------------------------------------------------------- dim_channel (SCD1 upsert)
    v_stats := ROW('dim_channel', 0, 0, 0, 0, 0, 0, 0);
    WITH src AS (SELECT * FROM staging.channels WHERE last_batch_id = p_batch_id),
    up AS (
        INSERT INTO warehouse.dim_channel AS d (channel_code, channel_name, channel_category)
        SELECT channel_code, channel_name, channel_category FROM src
        ON CONFLICT (channel_code) DO UPDATE
           SET channel_name = EXCLUDED.channel_name, channel_category = EXCLUDED.channel_category,
               dw_updated_at = now()
         WHERE (d.channel_name, d.channel_category)
               IS DISTINCT FROM (EXCLUDED.channel_name, EXCLUDED.channel_category)
        RETURNING (xmax = 0) AS is_insert
    )
    SELECT (SELECT count(*) FROM src), count(*) FILTER (WHERE is_insert), count(*) FILTER (WHERE NOT is_insert)
      INTO v_stats.received, v_stats.inserted, v_stats.updated FROM up;
    v_stats.valid := v_stats.received; v_stats.unchanged := v_stats.received - v_stats.inserted - v_stats.updated;
    RETURN NEXT v_stats;

    -- ------------------------------------------- dim_category (hierarchy flattened by recursive CTE)
    -- The whole (small) tree is recomputed so a renamed or re-parented node
    -- propagates its new path to every descendant. CYCLE guards against loops.
    v_stats := ROW('dim_category', 0, 0, 0, 0, 0, 0, 0);
    WITH RECURSIVE tree AS (
        SELECT c.category_id, c.category_name, c.parent_category_id,
               1 AS level, c.category_name::text AS category_path, c.category_name AS department_name
        FROM staging.categories c
        WHERE c.parent_category_id IS NULL
        UNION ALL
        SELECT c.category_id, c.category_name, c.parent_category_id,
               t.level + 1, t.category_path || ' > ' || c.category_name, t.department_name
        FROM staging.categories c
        JOIN tree t ON c.parent_category_id = t.category_id
    ) CYCLE category_id SET is_cycle USING cycle_path,
    flat AS (
        SELECT t.*, NOT EXISTS (SELECT 1 FROM staging.categories k WHERE k.parent_category_id = t.category_id) AS is_leaf
        FROM tree t WHERE NOT t.is_cycle
    ),
    up AS (
        INSERT INTO warehouse.dim_category AS d
               (category_id, category_name, parent_category_id, level, category_path, department_name, is_leaf)
        SELECT category_id, category_name, parent_category_id, level, category_path, department_name, is_leaf
        FROM flat
        ON CONFLICT (category_id) DO UPDATE
           SET category_name = EXCLUDED.category_name, parent_category_id = EXCLUDED.parent_category_id,
               level = EXCLUDED.level, category_path = EXCLUDED.category_path,
               department_name = EXCLUDED.department_name, is_leaf = EXCLUDED.is_leaf, dw_updated_at = now()
         WHERE (d.category_name, d.parent_category_id, d.level, d.category_path, d.department_name, d.is_leaf)
               IS DISTINCT FROM
               (EXCLUDED.category_name, EXCLUDED.parent_category_id, EXCLUDED.level, EXCLUDED.category_path,
                EXCLUDED.department_name, EXCLUDED.is_leaf)
        RETURNING (xmax = 0) AS is_insert
    )
    SELECT (SELECT count(*) FROM staging.categories), count(*) FILTER (WHERE is_insert), count(*) FILTER (WHERE NOT is_insert)
      INTO v_stats.received, v_stats.inserted, v_stats.updated FROM up;
    v_stats.valid := v_stats.received; v_stats.unchanged := v_stats.received - v_stats.inserted - v_stats.updated;
    RETURN NEXT v_stats;
END
$fn$;
