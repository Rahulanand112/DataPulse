-- name: historical_vs_current_attribution
-- title: Revenue by customer segment — as-recorded vs restated to current segment
-- category: history
-- objective: Show why SCD2 matters: revenue attributed to the segment at order time differs from a naive current-segment view.
-- techniques: two aggregations over the same facts joined with FULL JOIN, historical (SCD2) vs current (SCD1-style) attribution
-- params: (none)
-- outputs: segment, revenue_as_recorded, revenue_restated_current, difference
WITH historical AS (
    SELECT customer_segment_at_order AS segment, sum(net_sales_amount) AS revenue
    FROM marts.v_sales_lines WHERE is_recognized GROUP BY 1
), current_view AS (
    SELECT c.current_segment AS segment, sum(l.net_sales_amount) AS revenue
    FROM marts.v_sales_lines l
    JOIN marts.mv_customer_summary c USING (customer_id)
    WHERE l.is_recognized GROUP BY 1
)
SELECT coalesce(h.segment, c.segment) AS segment,
       coalesce(h.revenue, 0) AS revenue_as_recorded,
       coalesce(c.revenue, 0) AS revenue_restated_current,
       coalesce(c.revenue, 0) - coalesce(h.revenue, 0) AS difference
FROM historical h
FULL JOIN current_view c ON c.segment = h.segment
ORDER BY segment
