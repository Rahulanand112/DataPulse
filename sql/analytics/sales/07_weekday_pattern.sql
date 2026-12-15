-- name: weekday_pattern
-- title: Average daily revenue by day of week
-- category: sales
-- objective: Reveal intra-week purchase patterns using a per-day average (not a total) so days are comparable.
-- techniques: two-level aggregation via CTE (day totals, then averages), calendar spine so zero-sales days count
-- params: start_date:date=2025-07-01, end_date:date=2026-07-01
-- outputs: day_of_week, day_name, is_weekend, days_observed, avg_daily_revenue, avg_daily_orders, index_vs_mean
WITH days AS (
    SELECT c.full_date, c.day_of_week, c.day_name, c.is_weekend
    FROM marts.v_calendar c
    WHERE c.full_date >= %(start_date)s AND c.full_date < %(end_date)s
), daily AS (
    SELECT d.full_date, d.day_of_week, d.day_name, d.is_weekend,
           coalesce(sum(l.net_sales_amount) FILTER (WHERE l.is_recognized), 0) AS revenue,
           count(DISTINCT l.order_id) FILTER (WHERE l.is_recognized)           AS orders
    FROM days d LEFT JOIN marts.v_sales_lines l ON l.order_date = d.full_date
    GROUP BY d.full_date, d.day_of_week, d.day_name, d.is_weekend
)
SELECT day_of_week, day_name, is_weekend, count(*) AS days_observed,
       round(avg(revenue), 2) AS avg_daily_revenue,
       round(avg(orders), 2)  AS avg_daily_orders,
       round(avg(revenue) / nullif(avg(avg(revenue)) OVER (), 0), 3) AS index_vs_mean
FROM daily
GROUP BY day_of_week, day_name, is_weekend
ORDER BY day_of_week
