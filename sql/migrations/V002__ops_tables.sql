-- =============================================================================
-- V002 - Operations schema: batch manifests, run logs, rejects, data quality
-- =============================================================================

-- One row per source batch ever received. The content checksum makes reruns
-- idempotent and lets us refuse a reused batch_id that carries different data.
CREATE TABLE ops.batch_manifest (
    batch_id          text        PRIMARY KEY
                                  CONSTRAINT ck_batch_id_format CHECK (batch_id ~ '^[a-z0-9][a-z0-9_-]{2,63}$'),
    profile           text        NOT NULL,
    sequence_no       integer     NOT NULL CHECK (sequence_no > 0),
    source_uri        text        NOT NULL,
    content_checksum  char(64)    NOT NULL CHECK (content_checksum ~ '^[0-9a-f]{64}$'),
    file_checksums    jsonb       NOT NULL,
    record_counts     jsonb       NOT NULL,
    extracted_at      timestamptz NOT NULL,
    status            text        NOT NULL CHECK (status IN ('INGESTED', 'PUBLISHED', 'FAILED')),
    first_received_at timestamptz NOT NULL DEFAULT now(),
    ingested_at       timestamptz,
    published_at      timestamptz,
    publish_run_id    bigint,
    CONSTRAINT ck_published_has_ts CHECK (status <> 'PUBLISHED' OR published_at IS NOT NULL)
);
COMMENT ON TABLE ops.batch_manifest IS 'Registry of source batches; content_checksum = sha256 over the per-file sha256 values.';

-- One row per pipeline execution (load attempt, replay, quality rerun, refresh).
-- Written through a separate autocommit connection so that it survives the
-- rollback of a failed warehouse transaction.
CREATE TABLE ops.etl_run (
    run_id          bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_type        text        NOT NULL CHECK (run_type IN ('LOAD', 'QUALITY', 'REFRESH', 'RESET')),
    batch_id        text,
    status          text        NOT NULL CHECK (status IN ('RUNNING', 'SUCCEEDED', 'FAILED', 'SKIPPED', 'REJECTED')),
    started_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at     timestamptz,
    duration_ms     bigint GENERATED ALWAYS AS
                        ((extract(epoch FROM (finished_at - started_at)) * 1000)::bigint) STORED,
    message         text,
    error_class     text,
    error_detail    text,
    rows_received   bigint,
    rows_valid      bigint,
    rows_rejected   bigint,
    rows_duplicate  bigint,
    rows_inserted   bigint,
    rows_updated    bigint,
    rows_unchanged  bigint,
    triggered_by    text        NOT NULL DEFAULT current_user,
    CONSTRAINT ck_run_finished CHECK ((status = 'RUNNING') = (finished_at IS NULL)),
    CONSTRAINT ck_run_order    CHECK (finished_at IS NULL OR finished_at >= started_at)
);
CREATE INDEX ix_etl_run_batch ON ops.etl_run (batch_id, started_at DESC);
CREATE INDEX ix_etl_run_started ON ops.etl_run (started_at DESC);

CREATE TABLE ops.etl_step_log (
    step_id       bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id        bigint      NOT NULL REFERENCES ops.etl_run (run_id),
    step_name     text        NOT NULL,
    status        text        NOT NULL CHECK (status IN ('SUCCEEDED', 'FAILED')),
    started_at    timestamptz NOT NULL,
    finished_at   timestamptz NOT NULL,
    duration_ms   bigint GENERATED ALWAYS AS
                      ((extract(epoch FROM (finished_at - started_at)) * 1000)::bigint) STORED,
    rows_affected bigint,
    details       jsonb
);
CREATE INDEX ix_etl_step_run ON ops.etl_step_log (run_id);

-- Per-entity accounting for each load: received = valid + rejected,
-- valid = inserted + updated + unchanged.
CREATE TABLE ops.batch_entity_stats (
    run_id      bigint  NOT NULL REFERENCES ops.etl_run (run_id),
    batch_id    text    NOT NULL,
    entity      text    NOT NULL,
    received    bigint  NOT NULL CHECK (received >= 0),
    valid       bigint  NOT NULL CHECK (valid >= 0),
    rejected    bigint  NOT NULL CHECK (rejected >= 0),
    duplicates  bigint  NOT NULL CHECK (duplicates >= 0),
    inserted    bigint  NOT NULL CHECK (inserted >= 0),
    updated     bigint  NOT NULL CHECK (updated >= 0),
    unchanged   bigint  NOT NULL CHECK (unchanged >= 0),
    PRIMARY KEY (run_id, entity),
    CONSTRAINT ck_received_balance CHECK (received = valid + rejected)
);

-- Quarantine for every source record that could not be published.
CREATE TABLE ops.rejected_record (
    rejected_id        bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id           text        NOT NULL,
    run_id             bigint,
    source_entity      text        NOT NULL,
    source_record_id   text,
    raw_id             bigint,
    source_row_number  integer,
    error_category     text        NOT NULL CHECK (error_category IN (
                           'MALFORMED_ROW', 'MISSING_REQUIRED_FIELD', 'MALFORMED_NUMERIC', 'INVALID_FORMAT',
                           'INVALID_DATE', 'INVALID_QUANTITY', 'NEGATIVE_AMOUNT', 'UNSUPPORTED_VALUE',
                           'MISSING_FOREIGN_KEY', 'BUSINESS_RULE_VIOLATION', 'DUPLICATE', 'STALE_RECORD',
                           'CONFLICTING_VERSION', 'LATE_ARRIVING_CHANGE')),
    reason             text        NOT NULL,
    original_record    jsonb       NOT NULL,
    rejected_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_rejected_batch ON ops.rejected_record (batch_id, source_entity, error_category);

-- Data-quality check catalogue. check_sql receives the batch id as $1 and must
-- return exactly one row: (violations bigint, diagnostics jsonb).
CREATE TABLE ops.dq_check (
    check_id     text    PRIMARY KEY CHECK (check_id ~ '^DQ[0-9]{3}$'),
    check_name   text    NOT NULL UNIQUE,
    category     text    NOT NULL,
    severity     text    NOT NULL CHECK (severity IN ('CRITICAL', 'WARNING')),
    description  text    NOT NULL,
    check_sql    text    NOT NULL,
    enabled      boolean NOT NULL DEFAULT true
);

CREATE TABLE ops.dq_result (
    result_id        bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id           bigint      NOT NULL REFERENCES ops.etl_run (run_id),
    batch_id         text,
    check_id         text        NOT NULL REFERENCES ops.dq_check (check_id),
    check_name       text        NOT NULL,
    severity         text        NOT NULL CHECK (severity IN ('CRITICAL', 'WARNING')),
    status           text        NOT NULL CHECK (status IN ('PASS', 'FAIL')),
    violation_count  bigint      NOT NULL CHECK (violation_count >= 0),
    diagnostics      jsonb,
    executed_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_dq_result_run ON ops.dq_result (run_id);
CREATE INDEX ix_dq_result_batch ON ops.dq_result (batch_id, executed_at DESC);

CREATE TABLE ops.mview_refresh_log (
    refresh_id    bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id        bigint,
    mview_name    text        NOT NULL,
    refreshed_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    duration_ms   numeric(12, 3) NOT NULL,
    row_count     bigint      NOT NULL
);

-- The loader may append results but must never rewrite the check catalogue
-- (its SQL is executed dynamically, so only the migration role may change it).
REVOKE INSERT, UPDATE ON ops.dq_check FROM dp_etl_writer;
