-- =============================================================================
-- V005 - Warehouse star schema
-- =============================================================================
-- Conventions
--   * Business timezone: Asia/Kolkata. Calendar attributes use the IST date.
--   * Money: NUMERIC(12,2) for unit values, NUMERIC(14,2) for line totals, INR.
--   * SCD2 validity is HALF-OPEN: a version is valid for effective_from <= t < effective_to.
--     The open-ended current version uses effective_to = 9999-12-31 (not NULL, not
--     'infinity') so range predicates need no NULL handling and every client
--     library can represent the value.

-- ----------------------------------------------------------------- dim_date
CREATE TABLE warehouse.dim_date (
    date_key        integer  PRIMARY KEY CHECK (date_key BETWEEN 19000101 AND 99991231),
    full_date       date     NOT NULL UNIQUE,
    day_of_month    smallint NOT NULL CHECK (day_of_month BETWEEN 1 AND 31),
    day_of_week     smallint NOT NULL CHECK (day_of_week BETWEEN 1 AND 7),   -- ISO: Monday = 1
    day_name        text     NOT NULL,
    is_weekend      boolean  NOT NULL,
    day_of_year     smallint NOT NULL,
    iso_week        smallint NOT NULL CHECK (iso_week BETWEEN 1 AND 53),
    week_start_date date     NOT NULL,
    month           smallint NOT NULL CHECK (month BETWEEN 1 AND 12),
    month_name      text     NOT NULL,
    month_start     date     NOT NULL,
    year_month      char(7)  NOT NULL,
    quarter         smallint NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    year            smallint NOT NULL,
    fiscal_year     smallint NOT NULL,   -- Indian FY (Apr-Mar), labelled by the year it ends
    fiscal_quarter  smallint NOT NULL CHECK (fiscal_quarter BETWEEN 1 AND 4)
);
COMMENT ON TABLE warehouse.dim_date IS 'Calendar dimension, one row per IST calendar date. Grain: day.';

CREATE OR REPLACE FUNCTION warehouse.populate_dim_date(p_start date, p_end date)
RETURNS integer
LANGUAGE sql
AS $$
    WITH ins AS (
        INSERT INTO warehouse.dim_date
        SELECT to_char(d, 'YYYYMMDD')::int,
               d::date,
               extract(day FROM d)::smallint,
               extract(isodow FROM d)::smallint,
               trim(to_char(d, 'Day')),
               extract(isodow FROM d) IN (6, 7),
               extract(doy FROM d)::smallint,
               extract(week FROM d)::smallint,
               date_trunc('week', d)::date,
               extract(month FROM d)::smallint,
               trim(to_char(d, 'Month')),
               date_trunc('month', d)::date,
               to_char(d, 'YYYY-MM'),
               extract(quarter FROM d)::smallint,
               extract(year FROM d)::smallint,
               (extract(year FROM d) + CASE WHEN extract(month FROM d) >= 4 THEN 1 ELSE 0 END)::smallint,
               (((extract(month FROM d)::int + 8) % 12) / 3 + 1)::smallint
        FROM generate_series(p_start::timestamp, p_end::timestamp, interval '1 day') AS g(d)
        ON CONFLICT (date_key) DO NOTHING
        RETURNING 1
    )
    SELECT count(*)::int FROM ins;
$$;

SELECT warehouse.populate_dim_date(DATE '2020-01-01', DATE '2030-12-31');

-- --------------------------------------------------------- dim_order_status
-- The revenue-recognition policy lives in data, not in dashboard code.
CREATE TABLE warehouse.dim_order_status (
    status_code           text    PRIMARY KEY,
    status_name           text    NOT NULL,
    is_recognized_revenue boolean NOT NULL,
    is_terminal           boolean NOT NULL,
    description           text    NOT NULL
);
INSERT INTO warehouse.dim_order_status VALUES
    ('PENDING',   'Pending',   false, false, 'Order placed, payment/fulfilment in progress. Booked, not recognized.'),
    ('SHIPPED',   'Shipped',   false, false, 'Dispatched to customer. Control not yet transferred; not recognized.'),
    ('DELIVERED', 'Delivered', true,  true,  'Delivered to customer. Revenue is recognized.'),
    ('CANCELLED', 'Cancelled', false, true,  'Cancelled before fulfilment. Never recognized.'),
    ('REFUNDED',  'Refunded',  false, true,  'Fully refunded after delivery. Recognition reversed.');

-- ------------------------------------------------------- reference dimensions (SCD1)
CREATE TABLE warehouse.dim_region (
    region_key     smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    state_code     text NOT NULL UNIQUE,
    state_name     text NOT NULL,
    region_name    text NOT NULL,
    country        text NOT NULL,
    dw_inserted_at timestamptz NOT NULL DEFAULT now(),
    dw_updated_at  timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE warehouse.dim_region IS 'Geography at state grain (SCD1).';

CREATE TABLE warehouse.dim_channel (
    channel_key      smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    channel_code     text NOT NULL UNIQUE,
    channel_name     text NOT NULL,
    channel_category text NOT NULL,
    dw_inserted_at   timestamptz NOT NULL DEFAULT now(),
    dw_updated_at    timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE warehouse.dim_channel IS 'Sales channel (SCD1).';

-- Category hierarchy outrigger (department > category > sub-category); used for
-- recursive roll-ups. dim_product carries the flattened path for star joins.
CREATE TABLE warehouse.dim_category (
    category_key       integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    category_id        text NOT NULL UNIQUE,
    category_name      text NOT NULL,
    parent_category_id text,
    level              smallint NOT NULL CHECK (level >= 1),
    category_path      text NOT NULL,
    department_name    text NOT NULL,
    is_leaf            boolean NOT NULL,
    dw_inserted_at     timestamptz NOT NULL DEFAULT now(),
    dw_updated_at      timestamptz NOT NULL DEFAULT now()
);

-- ------------------------------------------------------------ dim_customer (SCD2)
-- SCD2 (history kept): segment, city, state_code, region_name
-- SCD1 (overwritten on every version): full_name, email, registration_date
CREATE TABLE warehouse.dim_customer (
    customer_key      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id       text        NOT NULL,
    full_name         text        NOT NULL,
    email             text        NOT NULL,
    segment           text        NOT NULL CHECK (segment IN ('Standard', 'Premium', 'Business')),
    city              text        NOT NULL,
    state_code        text        NOT NULL,
    region_name       text        NOT NULL,
    registration_date date        NOT NULL,
    effective_from    timestamptz NOT NULL,
    effective_to      timestamptz NOT NULL DEFAULT '9999-12-31 00:00:00+00',
    is_current        boolean     NOT NULL DEFAULT true,
    version           integer     NOT NULL CHECK (version >= 1),
    scd2_hash         char(32)    NOT NULL,
    source_updated_at timestamptz NOT NULL,
    batch_id          text        NOT NULL,
    dw_inserted_at    timestamptz NOT NULL DEFAULT now(),
    dw_updated_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_customer_interval CHECK (effective_from < effective_to),
    CONSTRAINT ck_customer_current  CHECK (is_current = (effective_to = '9999-12-31 00:00:00+00')),
    CONSTRAINT uq_customer_version  UNIQUE (customer_id, version),
    -- No two versions of the same customer may overlap in time.
    CONSTRAINT ex_customer_no_overlap EXCLUDE USING gist (
        customer_id WITH =,
        tstzrange(effective_from, effective_to, '[)') WITH &&)
);
-- At most one current version per business key.
CREATE UNIQUE INDEX ux_dim_customer_current ON warehouse.dim_customer (customer_id) WHERE is_current;
CREATE INDEX ix_dim_customer_lookup ON warehouse.dim_customer (customer_id, effective_from);
COMMENT ON TABLE warehouse.dim_customer IS 'Customer dimension, SCD Type 2 on segment/location; half-open validity [effective_from, effective_to).';

-- ------------------------------------------------------------- dim_product (SCD2)
-- SCD2: list_price, unit_cost, category_id, supplier_id
-- SCD1: product_name and the denormalised category/supplier descriptive names
CREATE TABLE warehouse.dim_product (
    product_key       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id        text           NOT NULL,
    product_name      text           NOT NULL,
    category_id       text           NOT NULL,
    category_name     text           NOT NULL,
    department_name   text           NOT NULL,
    category_path     text           NOT NULL,
    supplier_id       text           NOT NULL,
    supplier_name     text           NOT NULL,
    supplier_country  text           NOT NULL,
    unit_cost         numeric(12, 2) NOT NULL CHECK (unit_cost >= 0),
    list_price        numeric(12, 2) NOT NULL CHECK (list_price >= 0),
    effective_from    timestamptz    NOT NULL,
    effective_to      timestamptz    NOT NULL DEFAULT '9999-12-31 00:00:00+00',
    is_current        boolean        NOT NULL DEFAULT true,
    version           integer        NOT NULL CHECK (version >= 1),
    scd2_hash         char(32)       NOT NULL,
    source_updated_at timestamptz    NOT NULL,
    batch_id          text           NOT NULL,
    dw_inserted_at    timestamptz    NOT NULL DEFAULT now(),
    dw_updated_at     timestamptz    NOT NULL DEFAULT now(),
    CONSTRAINT ck_product_interval CHECK (effective_from < effective_to),
    CONSTRAINT ck_product_current  CHECK (is_current = (effective_to = '9999-12-31 00:00:00+00')),
    CONSTRAINT uq_product_version  UNIQUE (product_id, version),
    CONSTRAINT ex_product_no_overlap EXCLUDE USING gist (
        product_id WITH =,
        tstzrange(effective_from, effective_to, '[)') WITH &&)
);
CREATE UNIQUE INDEX ux_dim_product_current ON warehouse.dim_product (product_id) WHERE is_current;
CREATE INDEX ix_dim_product_lookup ON warehouse.dim_product (product_id, effective_from);
COMMENT ON TABLE warehouse.dim_product IS 'Product dimension, SCD Type 2 on price/cost/category/supplier.';

-- --------------------------------------------------------------- fact_sales
-- GRAIN: exactly one row per source order item (order_item_id).
-- Order-level attributes (customer, channel, region, date, status) are copied to
-- each line. Order-level shipping is allocated across lines proportionally to
-- gross line value (largest line absorbs rounding) so SUM(allocated_shipping)
-- per order equals the order's shipping fee exactly; it is NOT part of revenue.
CREATE TABLE warehouse.fact_sales (
    sales_key                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id                  text           NOT NULL,
    order_item_id             text           NOT NULL,
    customer_key              bigint         NOT NULL REFERENCES warehouse.dim_customer (customer_key),
    product_key               bigint         NOT NULL REFERENCES warehouse.dim_product (product_key),
    region_key                smallint       NOT NULL REFERENCES warehouse.dim_region (region_key),
    channel_key               smallint       NOT NULL REFERENCES warehouse.dim_channel (channel_key),
    order_date_key            integer        NOT NULL REFERENCES warehouse.dim_date (date_key),
    order_ts                  timestamptz    NOT NULL,
    status_code               text           NOT NULL REFERENCES warehouse.dim_order_status (status_code),
    quantity                  integer        NOT NULL CHECK (quantity > 0),
    unit_sale_price           numeric(12, 2) NOT NULL CHECK (unit_sale_price >= 0),
    discount_amount           numeric(12, 2) NOT NULL CHECK (discount_amount >= 0),
    unit_cost                 numeric(12, 2) NOT NULL CHECK (unit_cost >= 0),
    gross_sales_amount        numeric(14, 2) NOT NULL CHECK (gross_sales_amount >= 0),
    net_sales_amount          numeric(14, 2) NOT NULL CHECK (net_sales_amount >= 0),
    cogs_amount               numeric(14, 2) NOT NULL CHECK (cogs_amount >= 0),
    gross_profit_amount       numeric(14, 2) NOT NULL,
    allocated_shipping_amount numeric(12, 2) NOT NULL DEFAULT 0 CHECK (allocated_shipping_amount >= 0),
    source_updated_at         timestamptz    NOT NULL,
    ingested_at               timestamptz    NOT NULL,
    batch_id                  text           NOT NULL REFERENCES ops.batch_manifest (batch_id),
    first_batch_id            text           NOT NULL REFERENCES ops.batch_manifest (batch_id),
    dw_inserted_at            timestamptz    NOT NULL DEFAULT now(),
    dw_updated_at             timestamptz    NOT NULL DEFAULT now(),
    CONSTRAINT uq_fact_sales_order_item UNIQUE (order_item_id),
    CONSTRAINT ck_fact_discount CHECK (discount_amount <= gross_sales_amount)
);
COMMENT ON TABLE warehouse.fact_sales IS 'Sales fact. Grain: one row per source order item. Measures in INR.';
COMMENT ON COLUMN warehouse.fact_sales.net_sales_amount IS 'quantity * unit_sale_price - discount_amount. Excludes shipping and tax.';
COMMENT ON COLUMN warehouse.fact_sales.unit_cost IS 'Unit cost of the product version valid at order_ts (historical cost).';
