-- =============================================================================
-- Staging helper functions (repeatable)
-- =============================================================================
-- Validation is done with regular expressions plus PostgreSQL 16's
-- pg_input_is_valid(), which tests whether text is valid input for a type
-- WITHOUT raising an error, so a malformed value never aborts a set-based load.

-- Trim, collapse internal whitespace, map empty strings to NULL.
CREATE OR REPLACE FUNCTION staging.clean_text(p text)
RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT nullif(btrim(regexp_replace(p, '\s+', ' ', 'g')), '') $$;

-- Money: optional minus sign, up to 10 integer digits, at most 2 decimals, '.' separator.
CREATE OR REPLACE FUNCTION staging.is_money(p text)
RETURNS boolean LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT p ~ '^-?[0-9]{1,10}(\.[0-9]{1,2})?$' $$;

CREATE OR REPLACE FUNCTION staging.is_integer(p text)
RETURNS boolean LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT p ~ '^-?[0-9]{1,9}$' $$;

-- ISO-8601 timestamp WITH an explicit UTC offset; rejects special inputs such as
-- 'now' or 'infinity' that the timestamptz parser would otherwise accept.
CREATE OR REPLACE FUNCTION staging.to_ts(p text)
RETURNS timestamptz LANGUAGE sql STABLE PARALLEL SAFE AS
$$
    SELECT CASE
        WHEN p ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]+)?)?(Z|[+-][0-9]{2}(:?[0-9]{2})?)$'
             AND pg_input_is_valid(p, 'timestamptz')
        THEN p::timestamptz
    END
$$;

CREATE OR REPLACE FUNCTION staging.to_date(p text)
RETURNS date LANGUAGE sql STABLE PARALLEL SAFE AS
$$
    SELECT CASE
        WHEN p ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' AND pg_input_is_valid(p, 'date') THEN p::date
    END
$$;

-- Start of an IST calendar day as an absolute timestamp.
CREATE OR REPLACE FUNCTION staging.ist_day_start(p date)
RETURNS timestamptz LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT (p::timestamp AT TIME ZONE 'Asia/Kolkata') $$;

-- IST date key (YYYYMMDD) of an absolute timestamp.
CREATE OR REPLACE FUNCTION staging.ist_date_key(p timestamptz)
RETURNS integer LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT to_char(p AT TIME ZONE 'Asia/Kolkata', 'YYYYMMDD')::int $$;

-- Writes rejected rows from a validated temp table into ops.rejected_record.
-- Column `problem` holds 'CATEGORY|human readable reason' (reason may itself contain '|').
CREATE OR REPLACE FUNCTION staging.record_rejects(
    p_temp_table regclass, p_entity text, p_id_col text, p_batch_id text, p_run_id bigint)
RETURNS bigint
LANGUAGE plpgsql AS
$$
DECLARE
    v_count bigint;
BEGIN
    -- Identifiers are quoted with format(%I / %s on regclass); values are bound with USING.
    EXECUTE format(
        'INSERT INTO ops.rejected_record
             (batch_id, run_id, source_entity, source_record_id, raw_id, source_row_number,
              error_category, reason, original_record)
         SELECT $1, $2, $3, t.%I, t.raw_id, t.source_row_number,
                split_part(t.problem, ''|'', 1), substr(t.problem, strpos(t.problem, ''|'') + 1), t.original
         FROM %s t
         WHERE t.problem IS NOT NULL', p_id_col, p_temp_table)
    USING p_batch_id, p_run_id, p_entity;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END
$$;

-- Common shape of the statistics every staging/load function returns.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
                   WHERE n.nspname = 'staging' AND t.typname = 'load_stats') THEN
        CREATE TYPE staging.load_stats AS (
            entity     text,
            received   bigint,
            valid      bigint,
            rejected   bigint,
            duplicates bigint,
            inserted   bigint,
            updated    bigint,
            unchanged  bigint
        );
    END IF;
END
$$;
