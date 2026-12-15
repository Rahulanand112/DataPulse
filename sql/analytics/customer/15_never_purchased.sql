-- name: never_purchased
-- title: Registered customers without a completed purchase, by segment
-- category: customer
-- objective: Size the activation gap: registered customers who never completed an order.
-- techniques: LEFT JOIN anti-join (IS NULL), INNER JOIN contrast via conditional counts, GROUP BY
-- params: (none)
-- outputs: segment, registered_customers, purchasing_customers, never_purchased, activation_rate_pct
WITH current_customers AS (
    SELECT customer_id, segment FROM marts.v_customer_history WHERE is_current
), buyers AS (
    SELECT DISTINCT customer_id FROM marts.v_sales_lines WHERE is_recognized
)
SELECT cc.segment,
       count(*)                                      AS registered_customers,
       count(b.customer_id)                          AS purchasing_customers,
       count(*) FILTER (WHERE b.customer_id IS NULL) AS never_purchased,
       round(100.0 * count(b.customer_id) / nullif(count(*), 0), 2) AS activation_rate_pct
FROM current_customers cc
LEFT JOIN buyers b ON b.customer_id = cc.customer_id
GROUP BY cc.segment
ORDER BY cc.segment
