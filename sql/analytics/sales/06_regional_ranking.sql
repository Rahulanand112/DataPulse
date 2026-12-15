-- name: regional_ranking
-- title: State ranking within region and nationally
-- category: sales
-- objective: Identify leading and lagging states inside each sales region.
-- techniques: CTE, RANK() partitioned by region, DENSE_RANK() overall, ratio-to-total via SUM() OVER (PARTITION BY)
-- params: start_date:date=2025-07-01, end_date:date=2026-07-01
-- outputs: region_name, state_name, recognized_revenue, share_of_region_pct, rank_in_region, national_rank
WITH by_state AS (
    SELECT region_name, state_name,
           coalesce(sum(net_sales_amount) FILTER (WHERE is_recognized), 0) AS recognized_revenue,
           count(DISTINCT customer_id) FILTER (WHERE is_recognized)        AS customers
    FROM marts.v_sales_lines
    WHERE order_date >= %(start_date)s AND order_date < %(end_date)s
    GROUP BY region_name, state_name
)
SELECT region_name, state_name, customers, recognized_revenue,
       round(100 * recognized_revenue / nullif(sum(recognized_revenue) OVER (PARTITION BY region_name), 0), 2) AS share_of_region_pct,
       rank()       OVER (PARTITION BY region_name ORDER BY recognized_revenue DESC) AS rank_in_region,
       dense_rank() OVER (ORDER BY recognized_revenue DESC)                          AS national_rank
FROM by_state
ORDER BY region_name, rank_in_region
