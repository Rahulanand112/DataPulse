-- =============================================================================
-- V004 - Staging: persistent, typed, validated latest state of each entity
-- =============================================================================
-- Staging keeps exactly one row per business key: the newest valid version seen
-- so far (by source updated_at). `last_batch_id` marks rows touched by a batch so
-- that dimension and fact loads only process the delta. `row_hash` (md5 of all
-- business attributes, excluding timestamps) detects unchanged re-deliveries.

CREATE TABLE staging.regions (
    state_code    text PRIMARY KEY,
    state_name    text NOT NULL,
    region_name   text NOT NULL,
    country       text NOT NULL,
    updated_at    timestamptz NOT NULL,
    last_batch_id text NOT NULL,
    row_hash      char(32) NOT NULL
);

CREATE TABLE staging.channels (
    channel_code     text PRIMARY KEY,
    channel_name     text NOT NULL,
    channel_category text NOT NULL,
    updated_at       timestamptz NOT NULL,
    last_batch_id    text NOT NULL,
    row_hash         char(32) NOT NULL
);

CREATE TABLE staging.categories (
    category_id        text PRIMARY KEY,
    category_name      text NOT NULL,
    parent_category_id text,
    updated_at         timestamptz NOT NULL,
    last_batch_id      text NOT NULL,
    row_hash           char(32) NOT NULL,
    CHECK (parent_category_id IS DISTINCT FROM category_id)
);

CREATE TABLE staging.suppliers (
    supplier_id   text PRIMARY KEY,
    supplier_name text NOT NULL,
    country       text NOT NULL,
    updated_at    timestamptz NOT NULL,
    last_batch_id text NOT NULL,
    row_hash      char(32) NOT NULL
);

CREATE TABLE staging.customers (
    customer_id       text PRIMARY KEY,
    full_name         text NOT NULL,
    email             text NOT NULL,
    segment           text NOT NULL,
    city              text NOT NULL,
    state_code        text NOT NULL,
    registration_date date NOT NULL,
    updated_at        timestamptz NOT NULL,
    last_batch_id     text NOT NULL,
    row_hash          char(32) NOT NULL
);
CREATE INDEX ix_stg_customers_batch ON staging.customers (last_batch_id);

CREATE TABLE staging.products (
    product_id    text PRIMARY KEY,
    product_name  text NOT NULL,
    category_id   text NOT NULL,
    supplier_id   text NOT NULL,
    unit_cost     numeric(12, 2) NOT NULL CHECK (unit_cost >= 0),
    list_price    numeric(12, 2) NOT NULL CHECK (list_price >= 0),
    created_at    timestamptz NOT NULL,
    updated_at    timestamptz NOT NULL,
    last_batch_id text NOT NULL,
    row_hash      char(32) NOT NULL
);
CREATE INDEX ix_stg_products_batch ON staging.products (last_batch_id);

CREATE TABLE staging.orders (
    order_id        text PRIMARY KEY,
    customer_id     text NOT NULL,
    order_ts        timestamptz NOT NULL,
    channel_code    text NOT NULL,
    ship_state_code text NOT NULL,
    status          text NOT NULL,
    shipping_fee    numeric(12, 2) NOT NULL CHECK (shipping_fee >= 0),
    updated_at      timestamptz NOT NULL,
    last_batch_id   text NOT NULL,
    row_hash        char(32) NOT NULL
);
CREATE INDEX ix_stg_orders_batch ON staging.orders (last_batch_id);

CREATE TABLE staging.order_items (
    order_item_id   text PRIMARY KEY,
    order_id        text NOT NULL,
    product_id      text NOT NULL,
    quantity        integer NOT NULL CHECK (quantity > 0),
    unit_price      numeric(12, 2) NOT NULL CHECK (unit_price >= 0),
    discount_amount numeric(12, 2) NOT NULL CHECK (discount_amount >= 0),
    updated_at      timestamptz NOT NULL,
    last_batch_id   text NOT NULL,
    row_hash        char(32) NOT NULL,
    CHECK (discount_amount <= quantity * unit_price)
);
CREATE INDEX ix_stg_items_batch ON staging.order_items (last_batch_id);
CREATE INDEX ix_stg_items_order ON staging.order_items (order_id);
