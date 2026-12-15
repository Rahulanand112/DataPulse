-- name: cohort_retention
-- title: Monthly acquisition cohorts and retention (complete months only)
-- category: customer
-- objective: For each first-purchase month, the share of the cohort that purchased again N months later.
-- techniques: CTEs, MIN() per customer for cohort assignment, age(), explicit cohort-size denominator, data-completeness filter
-- params: max_offset:int=12
-- outputs: cohort_month, cohort_customers, months_since_first, active_customers, retention_pct
-- notes: activity months that are not yet complete (latest data month) are excluded so recent retention is not understated.
WITH activity AS (
    SELECT DISTINCT customer_id, month_start AS activity_month FROM marts.v_sales_lines WHERE is_recognized
), cohorts AS (
    SELECT customer_id, min(activity_month) AS cohort_month FROM activity GROUP BY customer_id
), last_complete AS (
    -- last fully observed month: if the data ends mid-month, that month is excluded
    SELECT (date_trunc('month', max(order_date) + 1) - interval '1 month')::date AS month_start
    FROM marts.v_sales_lines
), sizes AS (
    SELECT cohort_month, count(*) AS cohort_customers FROM cohorts GROUP BY cohort_month
)
SELECT c.cohort_month, s.cohort_customers,
       (extract(year FROM age(a.activity_month, c.cohort_month)) * 12
        + extract(month FROM age(a.activity_month, c.cohort_month)))::int AS months_since_first,
       count(DISTINCT a.customer_id) AS active_customers,
       round(100.0 * count(DISTINCT a.customer_id) / s.cohort_customers, 2) AS retention_pct
FROM cohorts c
JOIN activity a USING (customer_id)
JOIN sizes s USING (cohort_month)
CROSS JOIN last_complete lc
WHERE a.activity_month <= lc.month_start
  AND a.activity_month <= c.cohort_month + make_interval(months => %(max_offset)s)
GROUP BY c.cohort_month, s.cohort_customers, months_since_first
ORDER BY c.cohort_month, months_since_first
