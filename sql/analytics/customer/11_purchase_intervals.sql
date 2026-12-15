-- name: purchase_intervals
-- title: Days between consecutive orders by customer segment
-- category: customer
-- objective: Measure purchase frequency as the distribution of gaps between a customer's completed orders.
-- techniques: LAG over a per-customer partition, percentile_cont (median, P25, P75), aggregate over window output
-- params: (none)
-- outputs: current_segment, customers_with_repeat, intervals, p25_days, median_days, p75_days, avg_days
WITH orders AS (
    SELECT DISTINCT l.customer_id, l.order_id, l.order_ts
    FROM marts.v_sales_lines l
    WHERE l.is_recognized
), gaps AS (
    SELECT o.customer_id,
           extract(epoch FROM o.order_ts - lag(o.order_ts) OVER (PARTITION BY o.customer_id ORDER BY o.order_ts)) / 86400.0 AS gap_days
    FROM orders o
)
SELECT c.current_segment,
       count(DISTINCT g.customer_id) AS customers_with_repeat,
       count(*)                      AS intervals,
       round(percentile_cont(0.25) WITHIN GROUP (ORDER BY g.gap_days)::numeric, 1) AS p25_days,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY g.gap_days)::numeric, 1) AS median_days,
       round(percentile_cont(0.75) WITHIN GROUP (ORDER BY g.gap_days)::numeric, 1) AS p75_days,
       round(avg(g.gap_days)::numeric, 1) AS avg_days
FROM gaps g
JOIN marts.mv_customer_summary c USING (customer_id)
WHERE g.gap_days IS NOT NULL            -- the first order of each customer has no predecessor
GROUP BY c.current_segment
ORDER BY median_days
