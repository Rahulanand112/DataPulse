-- =============================================================================
-- V003 - Raw landing tables
-- =============================================================================
-- Every source column is stored as TEXT exactly as received so that malformed
-- values (e.g. '12,50' or '2026-02-30') are preserved for diagnosis. Typing and
-- validation happen later, in SQL, in the staging layer.
-- (batch_id, source_row_number) is unique: a batch file can never be landed twice.

CREATE TABLE raw.regions (
    raw_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id          text NOT NULL REFERENCES ops.batch_manifest (batch_id),
    source_file       text NOT NULL,
    source_row_number integer NOT NULL,
    ingested_at       timestamptz NOT NULL DEFAULT now(),
    state_code text, state_name text, region_name text, country text, updated_at text,
    UNIQUE (batch_id, source_row_number)
);

CREATE TABLE raw.channels (
    raw_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id          text NOT NULL REFERENCES ops.batch_manifest (batch_id),
    source_file       text NOT NULL,
    source_row_number integer NOT NULL,
    ingested_at       timestamptz NOT NULL DEFAULT now(),
    channel_code text, channel_name text, channel_category text, updated_at text,
    UNIQUE (batch_id, source_row_number)
);

CREATE TABLE raw.categories (
    raw_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id          text NOT NULL REFERENCES ops.batch_manifest (batch_id),
    source_file       text NOT NULL,
    source_row_number integer NOT NULL,
    ingested_at       timestamptz NOT NULL DEFAULT now(),
    category_id text, category_name text, parent_category_id text, updated_at text,
    UNIQUE (batch_id, source_row_number)
);

CREATE TABLE raw.suppliers (
    raw_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id          text NOT NULL REFERENCES ops.batch_manifest (batch_id),
    source_file       text NOT NULL,
    source_row_number integer NOT NULL,
    ingested_at       timestamptz NOT NULL DEFAULT now(),
    supplier_id text, supplier_name text, country text, updated_at text,
    UNIQUE (batch_id, source_row_number)
);

CREATE TABLE raw.customers (
    raw_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id          text NOT NULL REFERENCES ops.batch_manifest (batch_id),
    source_file       text NOT NULL,
    source_row_number integer NOT NULL,
    ingested_at       timestamptz NOT NULL DEFAULT now(),
    customer_id text, full_name text, email text, segment text, city text, state_code text,
    registration_date text, updated_at text,
    UNIQUE (batch_id, source_row_number)
);

CREATE TABLE raw.products (
    raw_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id          text NOT NULL REFERENCES ops.batch_manifest (batch_id),
    source_file       text NOT NULL,
    source_row_number integer NOT NULL,
    ingested_at       timestamptz NOT NULL DEFAULT now(),
    product_id text, product_name text, category_id text, supplier_id text, unit_cost text,
    list_price text, created_at text, updated_at text,
    UNIQUE (batch_id, source_row_number)
);

CREATE TABLE raw.orders (
    raw_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id          text NOT NULL REFERENCES ops.batch_manifest (batch_id),
    source_file       text NOT NULL,
    source_row_number integer NOT NULL,
    ingested_at       timestamptz NOT NULL DEFAULT now(),
    order_id text, customer_id text, order_ts text, channel_code text, ship_state_code text,
    status text, shipping_fee text, updated_at text,
    UNIQUE (batch_id, source_row_number)
);

CREATE TABLE raw.order_items (
    raw_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id          text NOT NULL REFERENCES ops.batch_manifest (batch_id),
    source_file       text NOT NULL,
    source_row_number integer NOT NULL,
    ingested_at       timestamptz NOT NULL DEFAULT now(),
    order_item_id text, order_id text, product_id text, quantity text, unit_price text,
    discount_amount text, updated_at text,
    UNIQUE (batch_id, source_row_number)
);
