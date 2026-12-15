# Database schema

Every column with its type, nullability, default, constraint and meaning is listed in
[DATA_DICTIONARY.md](DATA_DICTIONARY.md). That file is generated from the catalogue, so it always matches the
deployed schema. This page explains the model.

## Entity relationships

```mermaid
erDiagram
    dim_date ||--o{ fact_sales : "order_date_key"
    dim_customer ||--o{ fact_sales : "customer_key"
    dim_product ||--o{ fact_sales : "product_key"
    dim_region ||--o{ fact_sales : "region_key"
    dim_channel ||--o{ fact_sales : "channel_key"
    dim_order_status ||--o{ fact_sales : "status_code"
    dim_category ||--o{ dim_category : "parent_category_id"
    dim_category ||--o{ dim_product : "category_id (denormalised)"

    fact_sales {
        bigint sales_key PK
        text order_item_id UK
        text order_id
        timestamptz order_ts
        int quantity "CHECK > 0"
        numeric unit_sale_price "CHECK >= 0"
        numeric discount_amount "CHECK 0..gross"
        numeric unit_cost
        numeric gross_sales_amount
        numeric net_sales_amount
        numeric cogs_amount
        numeric gross_profit_amount
        numeric allocated_shipping_amount
        text batch_id
        text first_batch_id
    }
    dim_customer {
        bigint customer_key PK
        text customer_id
        int version
        text segment
        text city
        text state_code
        text region_name
        timestamptz effective_from
        timestamptz effective_to
        boolean is_current
    }
    dim_product {
        bigint product_key PK
        text product_id
        int version
        numeric unit_cost
        numeric list_price
        text category_id
        text supplier_id
        timestamptz effective_from
        timestamptz effective_to
        boolean is_current
    }
    dim_date {
        int date_key PK
        date full_date UK
        int year
        int quarter
        int month
        int iso_week
        boolean is_weekend
        int fiscal_year
    }
    dim_region {
        int region_key PK
        text state_code UK
        text region_name
        text country
    }
    dim_channel {
        int channel_key PK
        text channel_code UK
        text channel_category
    }
    dim_order_status {
        text status_code PK
        boolean is_recognized_revenue
    }
    dim_category {
        int category_key PK
        text category_id UK
        text parent_category_id
        int level
        text category_path
    }
```

## Fact table grain

`warehouse.fact_sales` has **one row per source order item**:
- `order_item_id` is the business key, with a UNIQUE constraint, and is the upsert conflict target;
- `sales_key` is the surrogate key;
- `order_id` is a degenerate dimension;
- order-level counts use `count(DISTINCT order_id)`.

Measures, all `numeric(14,2)` INR:

| measure | formula |
|---|---|
| gross_sales_amount | quantity × unit_sale_price |
| net_sales_amount | gross − discount_amount |
| cogs_amount | quantity × unit_cost of the product version valid at `order_ts` |
| gross_profit_amount | net − cogs |
| allocated_shipping_amount | order shipping fee × line gross ÷ order gross; remainder to the largest line |

CHECK constraints enforce `quantity > 0`, non-negative money and `discount ≤ gross`. The arithmetic of every
measure is verified after each load by the critical checks DQ010 (gross/net), DQ011 (cost/COGS/profit against the
referenced product version) and DQ012 (shipping allocation); a violation blocks publication.

## Dimensions

| dimension | key | history | business key | notes |
|---|---|---|---|---|
| dim_date | `date_key` YYYYMMDD | static | full_date | 2020-01-01 … 2030-12-31; ISO week, Indian fiscal year |
| dim_customer | identity | **SCD2** segment, city, state/region; **SCD1** name, email, registration date | customer_id | EXCLUDE no-overlap, partial unique current |
| dim_product | identity | **SCD2** list price, unit cost, category, supplier; **SCD1** name | product_id | same constraints |
| dim_region | identity | SCD1 | state_code | 20 states/UTs in 6 regions (North, South, East, West, Central, Northeast) |
| dim_channel | identity | SCD1 | channel_code | Mobile App, Website, Partner Marketplace, Retail Store, Call Centre |
| dim_category | identity | SCD1 | category_id | adjacency list + recursive `category_path`, `level`, `is_leaf` |
| dim_order_status | status_code | static | — | revenue recognition policy |

### SCD2 conventions

- Validity is half-open `[effective_from, effective_to)`; the current version has `effective_to = '9999-12-31'` and `is_current = true`.
- Version 1 starts at the registration date (customer, IST midnight) or the creation time (product). Later versions start at the source `updated_at` of the change.
- `ux_dim_*_current` (partial unique index) allows at most one current row per key.
- `EXCLUDE USING gist (customer_id WITH =, tstzrange(effective_from, effective_to) WITH &&)` makes overlaps physically impossible. DQ009 also checks for gaps and order.
- Changes are detected with `scd2_hash = md5(Type-2 attributes)`. An unchanged hash means no new version.

### Revenue and metric policy

| status | recognized revenue? | meaning |
|---|---|---|
| PENDING | no | placed, not shipped |
| SHIPPED | no | in transit |
| DELIVERED | **yes** | completed sale |
| CANCELLED | no | cancelled before delivery |
| REFUNDED | no | delivered then fully refunded |

- **Recognized revenue** = Σ net_sales_amount of DELIVERED lines. Shipping is excluded.
- **Completed orders** = distinct order_id with DELIVERED lines.
- **AOV** = recognized revenue ÷ completed orders.
- **Gross margin %** = recognized gross profit ÷ recognized revenue × 100.
- **Repeat purchase rate** = customers with ≥ 2 completed orders ÷ customers with ≥ 1.
- **Cohort retention** = customers of the cohort with a completed order in month *n* ÷ cohort size. Only complete calendar months are shown (the latest data month is excluded).

Ratios use `NULLIF(denominator, 0)` and `round(..., 2)`. Business dates are Asia/Kolkata.

## Schemas and roles

| schema | dp_etl_writer | dp_analytics_reader | admin |
|---|---|---|---|
| raw, staging | SELECT, INSERT, UPDATE, DELETE, TRUNCATE | — | owner |
| warehouse | SELECT, INSERT, UPDATE (no DELETE) | — | owner |
| ops | SELECT, INSERT, UPDATE (`dq_check` read-only) | — | owner |
| marts | SELECT, EXECUTE | SELECT, EXECUTE | owner |

The login users `datapulse_etl` and `datapulse_reader` inherit from the group roles. The reader has
`default_transaction_read_only = on` and `statement_timeout = 8000ms`.

## Migrations

- `sql/migrations/V###__*.sql` are versioned DDL. Each is applied once, recorded in `ops.schema_migration` with a
  checksum, and refused if edited after it was applied.
- `sql/{transformations,dimensions,facts,quality,marts}/R__NN_*.sql` hold the repeatable logic (functions, views,
  DQ catalogue). It is re-applied in filename order whenever any repeatable file changes.

`datapulse db init` is idempotent.
