-- name: supplier_scorecard
-- title: Supplier scorecard (suppliers above a revenue threshold)
-- category: product
-- objective: Rank suppliers by recognized revenue, margin and catalogue breadth, keeping only material suppliers.
-- techniques: GROUP BY over a materialized view, HAVING threshold, DENSE_RANK over aggregates
-- params: min_revenue:numeric=100000
-- outputs: supplier_id, supplier_name, products_sold, units_sold, recognized_revenue, gross_margin_pct, revenue_rank
SELECT p.supplier_id, p.supplier_name,
       count(*) FILTER (WHERE p.units_sold > 0)               AS products_sold,
       sum(p.units_sold)::bigint                              AS units_sold,
       sum(p.recognized_revenue)                              AS recognized_revenue,
       round(100 * sum(p.gross_profit) / nullif(sum(p.recognized_revenue), 0), 2) AS gross_margin_pct,
       dense_rank() OVER (ORDER BY sum(p.recognized_revenue) DESC) AS revenue_rank
FROM marts.mv_product_summary p
GROUP BY p.supplier_id, p.supplier_name
HAVING sum(p.recognized_revenue) >= %(min_revenue)s
ORDER BY revenue_rank
