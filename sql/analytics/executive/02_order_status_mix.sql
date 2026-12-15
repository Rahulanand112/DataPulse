-- name: order_status_mix
-- title: Order status mix and revenue-recognition policy by month
-- category: executive
-- objective: Show how many orders end in each status per month and how much booked net sales is excluded from recognized revenue.
-- techniques: CTE, conditional aggregation (FILTER), order-level roll-up before counting, NULLIF division guard
-- params: start_date:date=2025-07-01, end_date:date=2026-07-01
-- outputs: month_start, orders, delivered, in_flight, cancelled, refunded, cancellation_rate_pct, booked_net_sales, recognized_revenue
WITH orders AS (           -- one row per order: status is an order-level attribute
    SELECT order_id, month_start, min(status_code) AS status_code, bool_or(is_recognized) AS is_recognized,
           sum(net_sales_amount) AS net_sales
    FROM marts.v_sales_lines
    WHERE order_date >= %(start_date)s AND order_date < %(end_date)s
    GROUP BY order_id, month_start
)
SELECT month_start,
       count(*)                                                     AS orders,
       count(*) FILTER (WHERE status_code = 'DELIVERED')            AS delivered,
       count(*) FILTER (WHERE status_code IN ('PENDING', 'SHIPPED')) AS in_flight,
       count(*) FILTER (WHERE status_code = 'CANCELLED')            AS cancelled,
       count(*) FILTER (WHERE status_code = 'REFUNDED')             AS refunded,
       round(100.0 * count(*) FILTER (WHERE status_code = 'CANCELLED') / nullif(count(*), 0), 2) AS cancellation_rate_pct,
       sum(net_sales)                                               AS booked_net_sales,
       coalesce(sum(net_sales) FILTER (WHERE is_recognized), 0)     AS recognized_revenue
FROM orders
GROUP BY month_start
ORDER BY month_start
