-- =============================================================================
-- Analytical marts: business views, materialized views, metric functions
-- =============================================================================
-- The dashboard role (dp_analytics_reader) can read ONLY this schema. Views run
-- with their owner's privileges, so marts expose curated results without
-- granting access to warehouse/ops tables.
--
-- METRIC DEFINITIONS (single source of truth)
--   recognized line      : status with dim_order_status.is_recognized_revenue (DELIVERED)
--   recognized revenue   : SUM(net_sales_amount) over recognized lines (excl. shipping, tax)
--   gross profit         : SUM(gross_profit_amount) over recognized lines
--   gross margin %       : gross profit / recognized revenue * 100, NULL when revenue = 0
--   total orders         : COUNT(DISTINCT order_id), any status (booked demand)
--   completed orders     : COUNT(DISTINCT order_id) over recognized lines
--   average order value  : recognized revenue / completed orders (NOT per line)
--   unique customers     : COUNT(DISTINCT customer_id) over recognized lines
--   rounding             : money 2 dp, percentages 2 dp, applied only at the output

-- Rebuild cleanly: drop every view / materialized view in marts, then recreate.
-- (Materialized views are repopulated on creation.)
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN SELECT c.relname, c.relkind
             FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'marts' AND c.relkind IN ('v', 'm')
    LOOP
        EXECUTE format('DROP %s IF EXISTS marts.%I CASCADE',
                       CASE r.relkind WHEN 'v' THEN 'VIEW' ELSE 'MATERIALIZED VIEW' END, r.relname);
    END LOOP;
END
$$;

-- ---------------------------------------------------------------- base views
CREATE VIEW marts.v_calendar AS
SELECT date_key, full_date, day_of_week, day_name, is_weekend, iso_week, week_start_date,
       month, month_name, month_start, year_month, quarter, year, fiscal_year, fiscal_quarter
FROM warehouse.dim_date;

CREATE VIEW marts.v_order_status_policy AS
SELECT status_code, status_name, is_recognized_revenue, is_terminal, description
FROM warehouse.dim_order_status;

-- One row per order item with every dimension attribute resolved
-- (historical versions of customer/product as of the order).
CREATE VIEW marts.v_sales_lines AS
SELECT f.sales_key, f.order_id, f.order_item_id,
       d.full_date AS order_date, d.year, d.quarter, d.month, d.month_start, d.year_month,
       d.week_start_date, d.day_of_week, d.day_name, d.is_weekend, d.fiscal_year,
       f.order_ts, f.status_code, st.is_recognized_revenue AS is_recognized,
       c.customer_id, c.customer_key, c.segment AS customer_segment_at_order, c.version AS customer_version,
       r.state_code, r.state_name, r.region_name,
       ch.channel_code, ch.channel_name, ch.channel_category,
       p.product_id, p.product_key, p.product_name, p.category_name, p.department_name,
       p.supplier_id, p.supplier_name, p.list_price AS list_price_at_order, p.version AS product_version,
       f.quantity, f.unit_sale_price, f.discount_amount, f.unit_cost,
       f.gross_sales_amount, f.net_sales_amount, f.cogs_amount, f.gross_profit_amount,
       f.allocated_shipping_amount, f.batch_id
FROM warehouse.fact_sales f
JOIN warehouse.dim_date d          ON d.date_key = f.order_date_key
JOIN warehouse.dim_order_status st ON st.status_code = f.status_code
JOIN warehouse.dim_customer c      ON c.customer_key = f.customer_key
JOIN warehouse.dim_region r        ON r.region_key = f.region_key
JOIN warehouse.dim_channel ch      ON ch.channel_key = f.channel_key
JOIN warehouse.dim_product p       ON p.product_key = f.product_key;

-- ------------------------------------------------------- materialized views
-- Refreshed CONCURRENTLY inside the publishing transaction (ops.refresh_marts),
-- so they always reflect exactly the last successfully published batch and
-- readers are never blocked. Each needs a unique index for CONCURRENTLY.

-- Monthly revenue by region x channel: small, additive (an order has exactly one
-- month/region/channel), backs the executive trend and the monthly report.
CREATE MATERIALIZED VIEW marts.mv_monthly_revenue AS
SELECT d.month_start, r.region_name, ch.channel_name, ch.channel_category,
       count(DISTINCT f.order_id)                                                AS total_orders,
       count(DISTINCT f.order_id) FILTER (WHERE st.is_recognized_revenue)        AS completed_orders,
       coalesce(sum(f.net_sales_amount) FILTER (WHERE st.is_recognized_revenue), 0)    AS recognized_revenue,
       coalesce(sum(f.gross_profit_amount) FILTER (WHERE st.is_recognized_revenue), 0) AS gross_profit,
       coalesce(sum(f.quantity) FILTER (WHERE st.is_recognized_revenue), 0)::bigint    AS units_sold,
       coalesce(sum(f.discount_amount) FILTER (WHERE st.is_recognized_revenue), 0)     AS discount_total,
       coalesce(sum(f.net_sales_amount), 0)                                      AS booked_net_sales
FROM warehouse.fact_sales f
JOIN warehouse.dim_date d          ON d.date_key = f.order_date_key
JOIN warehouse.dim_order_status st ON st.status_code = f.status_code
JOIN warehouse.dim_region r        ON r.region_key = f.region_key
JOIN warehouse.dim_channel ch      ON ch.channel_key = f.channel_key
GROUP BY d.month_start, r.region_name, ch.channel_name, ch.channel_category;
CREATE UNIQUE INDEX ux_mv_monthly_revenue ON marts.mv_monthly_revenue (month_start, region_name, channel_name);

-- Lifetime product performance on current product attributes.
CREATE MATERIALIZED VIEW marts.mv_product_summary AS
WITH sales AS (
    SELECT p.product_id,
           count(DISTINCT f.order_id) FILTER (WHERE st.is_recognized_revenue)              AS completed_orders,
           coalesce(sum(f.quantity) FILTER (WHERE st.is_recognized_revenue), 0)::bigint    AS units_sold,
           coalesce(sum(f.gross_sales_amount) FILTER (WHERE st.is_recognized_revenue), 0)  AS gross_sales,
           coalesce(sum(f.discount_amount) FILTER (WHERE st.is_recognized_revenue), 0)     AS discount_total,
           coalesce(sum(f.net_sales_amount) FILTER (WHERE st.is_recognized_revenue), 0)    AS recognized_revenue,
           coalesce(sum(f.gross_profit_amount) FILTER (WHERE st.is_recognized_revenue), 0) AS gross_profit,
           min(f.order_ts) AS first_sale_ts,
           max(f.order_ts) AS last_sale_ts
    FROM warehouse.fact_sales f
    JOIN warehouse.dim_product p       ON p.product_key = f.product_key
    JOIN warehouse.dim_order_status st ON st.status_code = f.status_code
    GROUP BY p.product_id
)
SELECT cur.product_id, cur.product_name, cur.category_name, cur.department_name, cur.category_path,
       cur.supplier_id, cur.supplier_name, cur.list_price AS current_list_price, cur.unit_cost AS current_unit_cost,
       (SELECT count(*) FROM warehouse.dim_product v WHERE v.product_id = cur.product_id) AS price_versions,
       coalesce(s.completed_orders, 0) AS completed_orders,
       coalesce(s.units_sold, 0)       AS units_sold,
       coalesce(s.gross_sales, 0)      AS gross_sales,
       coalesce(s.discount_total, 0)   AS discount_total,
       coalesce(s.recognized_revenue, 0) AS recognized_revenue,
       coalesce(s.gross_profit, 0)     AS gross_profit,
       round(100 * s.gross_profit / nullif(s.recognized_revenue, 0), 2) AS gross_margin_pct,
       round(s.recognized_revenue / nullif(s.units_sold, 0), 2)         AS avg_net_unit_price,
       round(100 * s.discount_total / nullif(s.gross_sales, 0), 2)      AS discount_pct,
       s.first_sale_ts, s.last_sale_ts,
       rank() OVER (ORDER BY coalesce(s.recognized_revenue, 0) DESC)                                AS revenue_rank,
       dense_rank() OVER (PARTITION BY cur.department_name ORDER BY coalesce(s.recognized_revenue, 0) DESC) AS department_revenue_rank
FROM warehouse.dim_product cur
LEFT JOIN sales s ON s.product_id = cur.product_id
WHERE cur.is_current;
CREATE UNIQUE INDEX ux_mv_product_summary ON marts.mv_product_summary (product_id);

-- Lifetime customer performance (current attributes), the basis of RFM and cohorts.
CREATE MATERIALIZED VIEW marts.mv_customer_summary AS
WITH orders AS (
    -- order-level rollup first, so AOV and frequency are per ORDER, not per line
    SELECT c.customer_id, f.order_id, min(d.full_date) AS order_date,
           bool_or(st.is_recognized_revenue) AS is_recognized,
           sum(f.net_sales_amount) AS order_net, sum(f.gross_profit_amount) AS order_profit,
           sum(f.quantity) AS order_units
    FROM warehouse.fact_sales f
    JOIN warehouse.dim_customer c      ON c.customer_key = f.customer_key
    JOIN warehouse.dim_date d          ON d.date_key = f.order_date_key
    JOIN warehouse.dim_order_status st ON st.status_code = f.status_code
    GROUP BY c.customer_id, f.order_id
),
agg AS (
    SELECT customer_id,
           count(*) AS total_orders,
           count(*) FILTER (WHERE is_recognized) AS completed_orders,
           coalesce(sum(order_net) FILTER (WHERE is_recognized), 0)    AS recognized_revenue,
           coalesce(sum(order_profit) FILTER (WHERE is_recognized), 0) AS gross_profit,
           coalesce(sum(order_units) FILTER (WHERE is_recognized), 0)::bigint AS units_sold,
           min(order_date) FILTER (WHERE is_recognized) AS first_order_date,
           max(order_date) FILTER (WHERE is_recognized) AS last_order_date,
           count(DISTINCT date_trunc('month', order_date)) FILTER (WHERE is_recognized) AS active_months
    FROM orders
    GROUP BY customer_id
)
SELECT cur.customer_id, cur.segment AS current_segment, cur.city, cur.state_code, cur.region_name,
       cur.registration_date,
       (SELECT count(*) FROM warehouse.dim_customer v WHERE v.customer_id = cur.customer_id) AS segment_versions,
       coalesce(a.total_orders, 0)       AS total_orders,
       coalesce(a.completed_orders, 0)   AS completed_orders,
       coalesce(a.recognized_revenue, 0) AS recognized_revenue,
       coalesce(a.gross_profit, 0)       AS gross_profit,
       coalesce(a.units_sold, 0)         AS units_sold,
       round(a.recognized_revenue / nullif(a.completed_orders, 0), 2) AS avg_order_value,
       a.first_order_date, a.last_order_date,
       date_trunc('month', a.first_order_date)::date AS cohort_month,
       coalesce(a.active_months, 0) AS active_months
FROM warehouse.dim_customer cur
LEFT JOIN agg a ON a.customer_id = cur.customer_id
WHERE cur.is_current;
CREATE UNIQUE INDEX ux_mv_customer_summary ON marts.mv_customer_summary (customer_id);

-- ------------------------------------------------------------ sales views
-- Daily series with gap filling (days without sales appear with zeros),
-- 7-day rolling average and running total.
CREATE VIEW marts.v_daily_sales AS
WITH span AS (
    SELECT min(order_date_key) AS lo, max(order_date_key) AS hi FROM warehouse.fact_sales
),
daily AS (
    SELECT f.order_date_key,
           count(DISTINCT f.order_id) AS total_orders,
           count(DISTINCT f.order_id) FILTER (WHERE st.is_recognized_revenue) AS completed_orders,
           coalesce(sum(f.net_sales_amount) FILTER (WHERE st.is_recognized_revenue), 0)    AS recognized_revenue,
           coalesce(sum(f.gross_profit_amount) FILTER (WHERE st.is_recognized_revenue), 0) AS gross_profit,
           coalesce(sum(f.quantity) FILTER (WHERE st.is_recognized_revenue), 0)            AS units_sold
    FROM warehouse.fact_sales f
    JOIN warehouse.dim_order_status st ON st.status_code = f.status_code
    GROUP BY f.order_date_key
)
SELECT d.full_date AS order_date, d.day_name, d.is_weekend,
       coalesce(x.total_orders, 0)       AS total_orders,
       coalesce(x.completed_orders, 0)   AS completed_orders,
       coalesce(x.recognized_revenue, 0) AS recognized_revenue,
       coalesce(x.gross_profit, 0)       AS gross_profit,
       coalesce(x.units_sold, 0)         AS units_sold,
       round(avg(coalesce(x.recognized_revenue, 0)) OVER (ORDER BY d.full_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW), 2)
           AS rolling_7d_avg_revenue,
       sum(coalesce(x.recognized_revenue, 0)) OVER (ORDER BY d.full_date ROWS UNBOUNDED PRECEDING) AS running_revenue
FROM warehouse.dim_date d
CROSS JOIN span
LEFT JOIN daily x ON x.order_date_key = d.date_key
WHERE d.date_key BETWEEN span.lo AND span.hi;

-- Monthly series with MoM / YoY growth, running total and 3-month rolling average.
CREATE VIEW marts.v_monthly_sales AS
WITH m AS (
    SELECT month_start,
           sum(total_orders) AS total_orders, sum(completed_orders) AS completed_orders,
           sum(recognized_revenue) AS recognized_revenue, sum(gross_profit) AS gross_profit,
           sum(units_sold) AS units_sold
    FROM marts.mv_monthly_revenue
    GROUP BY month_start
)
SELECT m.month_start, to_char(m.month_start, 'YYYY-MM') AS year_month,
       m.total_orders, m.completed_orders, m.recognized_revenue, m.gross_profit, m.units_sold,
       round(100 * m.gross_profit / nullif(m.recognized_revenue, 0), 2) AS gross_margin_pct,
       round(m.recognized_revenue / nullif(m.completed_orders, 0), 2)   AS avg_order_value,
       lag(m.recognized_revenue) OVER w AS prev_month_revenue,
       round(100 * (m.recognized_revenue - lag(m.recognized_revenue) OVER w)
                 / nullif(lag(m.recognized_revenue) OVER w, 0), 2) AS mom_growth_pct,
       py.recognized_revenue AS same_month_last_year_revenue,
       round(100 * (m.recognized_revenue - py.recognized_revenue) / nullif(py.recognized_revenue, 0), 2) AS yoy_growth_pct,
       sum(m.recognized_revenue) OVER (ORDER BY m.month_start ROWS UNBOUNDED PRECEDING) AS running_revenue,
       round(avg(m.recognized_revenue) OVER (ORDER BY m.month_start ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 2)
           AS rolling_3m_avg_revenue
FROM m
LEFT JOIN m py ON py.month_start = (m.month_start - interval '1 year')::date
WINDOW w AS (ORDER BY m.month_start);

CREATE VIEW marts.v_regional_performance AS
WITH s AS (
    SELECT region_name, state_name,
           count(DISTINCT order_id) FILTER (WHERE is_recognized) AS completed_orders,
           count(DISTINCT customer_id) FILTER (WHERE is_recognized) AS customers,
           coalesce(sum(net_sales_amount) FILTER (WHERE is_recognized), 0) AS recognized_revenue,
           coalesce(sum(gross_profit_amount) FILTER (WHERE is_recognized), 0) AS gross_profit
    FROM marts.v_sales_lines
    GROUP BY region_name, state_name
)
SELECT s.*,
       round(100 * s.recognized_revenue / nullif(sum(s.recognized_revenue) OVER (), 0), 2) AS revenue_share_pct,
       round(100 * s.recognized_revenue / nullif(sum(s.recognized_revenue) OVER (PARTITION BY s.region_name), 0), 2)
           AS share_of_region_pct,
       dense_rank() OVER (PARTITION BY s.region_name ORDER BY s.recognized_revenue DESC) AS rank_in_region,
       rank() OVER (ORDER BY s.recognized_revenue DESC) AS overall_rank
FROM s;

-- Seasonality: each calendar month's average monthly revenue relative to the
-- overall monthly average (index 100 = average month). Descriptive only.
CREATE VIEW marts.v_seasonality AS
WITH monthly AS (
    SELECT month_start, extract(month FROM month_start)::int AS month_no, sum(recognized_revenue) AS revenue
    FROM marts.mv_monthly_revenue GROUP BY month_start
)
SELECT month_no, to_char(make_date(2000, month_no, 1), 'Mon') AS month_name,
       count(*) AS months_observed,
       round(avg(revenue), 2) AS avg_monthly_revenue,
       round(100 * avg(revenue) / nullif((SELECT avg(revenue) FROM monthly), 0), 1) AS seasonal_index
FROM monthly
GROUP BY month_no
ORDER BY month_no;

-- ------------------------------------------------------------ customer views
CREATE VIEW marts.v_customer_performance AS
SELECT s.*,
       rank() OVER (ORDER BY s.recognized_revenue DESC) AS revenue_rank,
       ntile(10) OVER (ORDER BY s.recognized_revenue DESC, s.customer_id) AS revenue_decile,
       round(100 * s.recognized_revenue / nullif(sum(s.recognized_revenue) OVER (), 0), 4) AS revenue_share_pct
FROM marts.mv_customer_summary s;

-- RFM as of the day after the latest recognized order. Quintiles via NTILE with
-- customer_id as deterministic tie-breaker. Score 5 = best.
CREATE VIEW marts.v_rfm_segments AS
WITH ref AS (
    SELECT max(last_order_date) + 1 AS as_of_date FROM marts.mv_customer_summary
),
base AS (
    SELECT s.customer_id, s.current_segment, s.region_name, ref.as_of_date,
           (ref.as_of_date - s.last_order_date) AS recency_days,
           s.completed_orders AS frequency,
           s.recognized_revenue AS monetary
    FROM marts.mv_customer_summary s CROSS JOIN ref
    WHERE s.completed_orders > 0
),
scored AS (
    SELECT b.*,
           ntile(5) OVER (ORDER BY b.recency_days DESC, b.customer_id) AS r_score,
           ntile(5) OVER (ORDER BY b.frequency, b.monetary, b.customer_id) AS f_score,
           ntile(5) OVER (ORDER BY b.monetary, b.customer_id) AS m_score
    FROM base b
)
SELECT s.*,
       s.r_score::text || s.f_score::text || s.m_score::text AS rfm_code,
       CASE
           WHEN s.r_score >= 4 AND s.f_score >= 4 THEN 'Champions'
           WHEN s.r_score >= 3 AND s.f_score >= 3 THEN 'Loyal'
           WHEN s.r_score >= 4 AND s.f_score <= 2 THEN 'New / Promising'
           WHEN s.r_score <= 2 AND s.f_score >= 4 THEN 'At Risk'
           WHEN s.r_score <= 2 AND s.f_score <= 2 THEN 'Hibernating'
           ELSE 'Needs Attention'
       END AS rfm_segment
FROM scored s;

-- Monthly acquisition cohorts (month of first RECOGNIZED order) and retention.
-- Denominator: cohort size. A customer is "active" in a month if they have at
-- least one recognized order that month. Only COMPLETE calendar months are
-- reported: the month containing the latest order is excluded unless the data
-- runs to its last day, so the most recent cell is never understated.
CREATE VIEW marts.v_customer_cohorts AS
WITH activity AS (
    SELECT DISTINCT customer_id, month_start FROM marts.v_sales_lines WHERE is_recognized
),
bounds AS (
    SELECT CASE WHEN max_date = (date_trunc('month', max_date) + interval '1 month - 1 day')::date
                THEN date_trunc('month', max_date)::date
                ELSE (date_trunc('month', max_date) - interval '1 month')::date END AS last_complete_month
    FROM (SELECT max(order_date) AS max_date FROM marts.v_sales_lines) x
),
firsts AS (
    SELECT customer_id, min(month_start) AS cohort_month FROM activity GROUP BY customer_id
),
sizes AS (
    SELECT cohort_month, count(*) AS cohort_customers FROM firsts GROUP BY cohort_month
)
SELECT f.cohort_month, z.cohort_customers, a.month_start AS activity_month,
       ((extract(year FROM a.month_start) - extract(year FROM f.cohort_month)) * 12
        + extract(month FROM a.month_start) - extract(month FROM f.cohort_month))::int AS months_since_first,
       count(*) AS active_customers,
       round(100.0 * count(*) / z.cohort_customers, 2) AS retention_pct
FROM firsts f
JOIN activity a USING (customer_id)
JOIN sizes z USING (cohort_month)
CROSS JOIN bounds b
WHERE f.cohort_month <= b.last_complete_month
  AND a.month_start <= b.last_complete_month
GROUP BY f.cohort_month, z.cohort_customers, a.month_start;

-- Full SCD2 history per customer with the sales attributed to each version.
CREATE VIEW marts.v_customer_history AS
SELECT c.customer_id, c.version, c.segment, c.city, c.state_code, c.region_name,
       c.effective_from, c.effective_to, c.is_current,
       lag(c.segment) OVER (PARTITION BY c.customer_id ORDER BY c.version) AS previous_segment,
       count(f.sales_key) AS order_lines,
       coalesce(sum(f.net_sales_amount) FILTER (WHERE st.is_recognized_revenue), 0) AS recognized_revenue
FROM warehouse.dim_customer c
LEFT JOIN warehouse.fact_sales f        ON f.customer_key = c.customer_key
LEFT JOIN warehouse.dim_order_status st ON st.status_code = f.status_code
GROUP BY c.customer_key;

CREATE VIEW marts.v_segment_transitions AS
WITH v AS (
    SELECT customer_id, version, segment, effective_from,
           lag(segment) OVER (PARTITION BY customer_id ORDER BY version) AS from_segment
    FROM warehouse.dim_customer
)
SELECT from_segment, segment AS to_segment, count(*) AS transitions,
       min(effective_from) AS first_seen, max(effective_from) AS last_seen
FROM v
WHERE from_segment IS NOT NULL AND from_segment <> segment
GROUP BY from_segment, segment;

-- ------------------------------------------------------------- product views
CREATE VIEW marts.v_product_performance AS
SELECT * FROM marts.mv_product_summary;

CREATE VIEW marts.v_category_performance AS
SELECT department_name, category_name,
       count(*) AS products,
       sum(units_sold) AS units_sold,
       sum(recognized_revenue) AS recognized_revenue,
       sum(gross_profit) AS gross_profit,
       round(100 * sum(gross_profit) / nullif(sum(recognized_revenue), 0), 2) AS gross_margin_pct,
       round(100 * sum(recognized_revenue) / nullif(sum(sum(recognized_revenue)) OVER (), 0), 2) AS revenue_share_pct
FROM marts.mv_product_summary
GROUP BY department_name, category_name;

CREATE VIEW marts.v_supplier_performance AS
SELECT supplier_id, supplier_name,
       count(*) AS products,
       count(*) FILTER (WHERE units_sold > 0) AS products_sold,
       sum(units_sold) AS units_sold,
       sum(recognized_revenue) AS recognized_revenue,
       sum(gross_profit) AS gross_profit,
       round(100 * sum(gross_profit) / nullif(sum(recognized_revenue), 0), 2) AS gross_margin_pct,
       rank() OVER (ORDER BY sum(recognized_revenue) DESC) AS revenue_rank
FROM marts.mv_product_summary
GROUP BY supplier_id, supplier_name;

-- Discount bands: descriptive comparison only (no causal claim).
CREATE VIEW marts.v_discount_bands AS
WITH lines AS (
    SELECT CASE
               WHEN gross_sales_amount = 0 OR discount_amount = 0 THEN '0% (none)'
               WHEN discount_amount / gross_sales_amount <= 0.05 THEN '0-5%'
               WHEN discount_amount / gross_sales_amount <= 0.10 THEN '5-10%'
               WHEN discount_amount / gross_sales_amount <= 0.15 THEN '10-15%'
               ELSE '>15%'
           END AS discount_band,
           CASE
               WHEN gross_sales_amount = 0 OR discount_amount = 0 THEN 0
               WHEN discount_amount / gross_sales_amount <= 0.05 THEN 1
               WHEN discount_amount / gross_sales_amount <= 0.10 THEN 2
               WHEN discount_amount / gross_sales_amount <= 0.15 THEN 3
               ELSE 4
           END AS band_order,
           *
    FROM marts.v_sales_lines
    WHERE is_recognized
)
SELECT discount_band, band_order,
       count(*) AS order_lines,
       count(DISTINCT order_id) AS orders,
       sum(quantity) AS units_sold,
       round(avg(quantity), 2) AS avg_units_per_line,
       sum(net_sales_amount) AS recognized_revenue,
       sum(gross_profit_amount) AS gross_profit,
       round(100 * sum(gross_profit_amount) / nullif(sum(net_sales_amount), 0), 2) AS gross_margin_pct
FROM lines
GROUP BY discount_band, band_order;

-- Price history from SCD2 versions, with change vs the previous version.
CREATE VIEW marts.v_product_price_history AS
SELECT p.product_id, p.product_name, p.department_name, p.category_name, p.version,
       p.list_price, p.unit_cost,
       round(100 * (p.list_price - p.unit_cost) / nullif(p.list_price, 0), 2) AS list_margin_pct,
       lag(p.list_price) OVER w AS previous_list_price,
       round(100 * (p.list_price - lag(p.list_price) OVER w) / nullif(lag(p.list_price) OVER w, 0), 2)
           AS price_change_pct,
       p.effective_from, p.effective_to, p.is_current
FROM warehouse.dim_product p
WINDOW w AS (PARTITION BY p.product_id ORDER BY p.version);

-- ---------------------------------------------------------------- category hierarchy (exposed to readers)
-- Adjacency list of the category tree plus the per-leaf recognised revenue, so the
-- analytics library can demonstrate a recursive roll-up without warehouse access.
CREATE VIEW marts.v_category_hierarchy AS
SELECT c.category_id, c.category_name, c.parent_category_id, c.level, c.category_path, c.department_name, c.is_leaf,
       coalesce(sum(f.net_sales_amount) FILTER (WHERE s.is_recognized_revenue), 0) AS direct_recognized_revenue,
       coalesce(sum(f.quantity) FILTER (WHERE s.is_recognized_revenue), 0)         AS direct_units_sold
FROM warehouse.dim_category c
LEFT JOIN warehouse.dim_product p ON p.category_id = c.category_id
LEFT JOIN warehouse.fact_sales f ON f.product_key = p.product_key
LEFT JOIN warehouse.dim_order_status s ON s.status_code = f.status_code
GROUP BY c.category_id, c.category_name, c.parent_category_id, c.level, c.category_path, c.department_name, c.is_leaf;
COMMENT ON VIEW marts.v_category_hierarchy IS 'Category adjacency list with revenue attributed directly to each (leaf) category.';
