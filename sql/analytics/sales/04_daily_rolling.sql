-- name: daily_rolling
-- title: Daily recognized revenue with 7-day rolling average and in-period running total
-- category: sales
-- objective: Smooth day-to-day noise to reveal the short-term trend for a chosen window.
-- techniques: generate_series calendar spine, LEFT JOIN, ROWS BETWEEN 6 PRECEDING window frame, running SUM
-- params: start_date:date=2026-04-01, end_date:date=2026-07-01
-- outputs: order_date, completed_orders, recognized_revenue, rolling_7d_avg, running_revenue
WITH days AS (
    SELECT d::date AS order_date FROM generate_series(%(start_date)s::date, %(end_date)s::date - 1, interval '1 day') d
)
SELECT d.order_date,
       count(DISTINCT l.order_id) FILTER (WHERE l.is_recognized)            AS completed_orders,
       coalesce(sum(l.net_sales_amount) FILTER (WHERE l.is_recognized), 0) AS recognized_revenue,
       round(avg(coalesce(sum(l.net_sales_amount) FILTER (WHERE l.is_recognized), 0))
             OVER (ORDER BY d.order_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW), 2) AS rolling_7d_avg,
       sum(coalesce(sum(l.net_sales_amount) FILTER (WHERE l.is_recognized), 0))
             OVER (ORDER BY d.order_date)                                   AS running_revenue
FROM days d
LEFT JOIN marts.v_sales_lines l ON l.order_date = d.order_date
GROUP BY d.order_date
ORDER BY d.order_date
