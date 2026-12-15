-- name: repeat_purchase_rate
-- title: Repeat purchase rate by acquisition year
-- category: customer
-- objective: Share of purchasing customers who completed two or more orders, per first-purchase year.
-- techniques: CTE, GROUP BY with HAVING on the customer level, conditional aggregation, explicit denominator
-- params: (none)
-- outputs: acquisition_year, purchasing_customers, repeat_customers, repeat_purchase_rate_pct, avg_orders_per_customer
-- notes: denominator = customers with at least one completed (DELIVERED) order. Recent cohorts have had less time to repeat.
WITH per_customer AS (
    SELECT customer_id, min(order_date) AS first_purchase, count(DISTINCT order_id) AS completed_orders
    FROM marts.v_sales_lines
    WHERE is_recognized
    GROUP BY customer_id
    HAVING count(DISTINCT order_id) >= 1
)
SELECT extract(year FROM first_purchase)::int AS acquisition_year,
       count(*)                                     AS purchasing_customers,
       count(*) FILTER (WHERE completed_orders >= 2) AS repeat_customers,
       round(100.0 * count(*) FILTER (WHERE completed_orders >= 2) / nullif(count(*), 0), 2) AS repeat_purchase_rate_pct,
       round(avg(completed_orders), 2)              AS avg_orders_per_customer
FROM per_customer
GROUP BY 1
ORDER BY 1
