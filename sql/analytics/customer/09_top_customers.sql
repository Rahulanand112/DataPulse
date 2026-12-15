-- name: top_customers
-- title: Highest-value customers with revenue deciles
-- category: customer
-- objective: List the top customers by recognized revenue together with their share and decile.
-- techniques: window ROW_NUMBER, NTILE deciles, ratio-to-total, parameterised LIMIT
-- params: top_n:int=20
-- outputs: revenue_rank, customer_id, current_segment, region_name, completed_orders, recognized_revenue, avg_order_value, revenue_share_pct, revenue_decile
WITH ranked AS (
    SELECT customer_id, current_segment, region_name, completed_orders, recognized_revenue, avg_order_value,
           row_number() OVER (ORDER BY recognized_revenue DESC, customer_id) AS revenue_rank,
           ntile(10)    OVER (ORDER BY recognized_revenue DESC, customer_id) AS revenue_decile,
           round(100 * recognized_revenue / nullif(sum(recognized_revenue) OVER (), 0), 3) AS revenue_share_pct
    FROM marts.mv_customer_summary
    WHERE completed_orders > 0
)
SELECT revenue_rank, customer_id, current_segment, region_name, completed_orders, recognized_revenue,
       avg_order_value, revenue_share_pct, revenue_decile
FROM ranked
WHERE revenue_rank <= %(top_n)s
ORDER BY revenue_rank
