-- name: monthly_growth
-- title: Monthly revenue with MoM / YoY growth, running total and 3-month rolling average
-- category: sales
-- objective: Track recognized revenue month by month and its momentum.
-- techniques: generate_series gap filling, LEFT JOIN, LAG (1 and 12 periods), running SUM window, ROWS-framed rolling AVG
-- params: start_date:date=2024-01-01, end_date:date=2026-07-01
-- outputs: month_start, recognized_revenue, mom_growth_pct, yoy_growth_pct, running_revenue, rolling_3m_avg
WITH months AS (
    SELECT generate_series(date_trunc('month', %(start_date)s::date), %(end_date)s::date - 1, interval '1 month')::date AS month_start
), monthly AS (
    SELECT m.month_start,
           coalesce(sum(l.net_sales_amount) FILTER (WHERE l.is_recognized), 0) AS recognized_revenue,
           count(DISTINCT l.order_id) FILTER (WHERE l.is_recognized)           AS completed_orders
    FROM months m
    LEFT JOIN marts.v_sales_lines l ON l.month_start = m.month_start
    GROUP BY m.month_start
)
SELECT month_start, completed_orders, recognized_revenue,
       round(100 * (recognized_revenue - lag(recognized_revenue) OVER w)
             / nullif(lag(recognized_revenue) OVER w, 0), 2)                    AS mom_growth_pct,
       -- LAG(12) is only a valid YoY comparison because the month series has no gaps
       round(100 * (recognized_revenue - lag(recognized_revenue, 12) OVER w)
             / nullif(lag(recognized_revenue, 12) OVER w, 0), 2)                AS yoy_growth_pct,
       sum(recognized_revenue) OVER (w ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_revenue,
       round(avg(recognized_revenue) OVER (w ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 2) AS rolling_3m_avg
FROM monthly
WINDOW w AS (ORDER BY month_start)
ORDER BY month_start
