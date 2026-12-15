-- name: above_segment_average
-- title: Customers out-performing their own segment average
-- category: customer
-- objective: Find customers whose lifetime recognized revenue exceeds the average of customers in the same current segment.
-- techniques: correlated subquery (inner query references the outer row's segment), ORDER BY with LIMIT
-- params: top_n:int=25
-- outputs: customer_id, current_segment, recognized_revenue, segment_avg_revenue, uplift_pct
SELECT c.customer_id, c.current_segment, c.recognized_revenue,
       round((SELECT avg(x.recognized_revenue) FROM marts.mv_customer_summary x
               WHERE x.current_segment = c.current_segment AND x.completed_orders > 0), 2) AS segment_avg_revenue,
       round(100 * (c.recognized_revenue
                    / (SELECT avg(x.recognized_revenue) FROM marts.mv_customer_summary x
                        WHERE x.current_segment = c.current_segment AND x.completed_orders > 0) - 1), 1) AS uplift_pct
FROM marts.mv_customer_summary c
WHERE c.completed_orders > 0
  AND c.recognized_revenue > (SELECT avg(x.recognized_revenue) FROM marts.mv_customer_summary x
                               WHERE x.current_segment = c.current_segment AND x.completed_orders > 0)
ORDER BY uplift_pct DESC
LIMIT %(top_n)s
