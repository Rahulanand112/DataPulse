-- name: margin_percentiles
-- title: Distribution of product gross margins by department
-- category: product
-- objective: Compare margin dispersion (not only averages) across departments.
-- techniques: percentile_cont ordered-set aggregates (P10/P50/P90), FILTER, HAVING to drop products without sales
-- params: (none)
-- outputs: department_name, products, p10_margin_pct, median_margin_pct, p90_margin_pct, revenue_weighted_margin_pct
WITH product_margin AS (
    SELECT department_name, product_id,
           sum(net_sales_amount) FILTER (WHERE is_recognized)    AS revenue,
           sum(gross_profit_amount) FILTER (WHERE is_recognized) AS profit
    FROM marts.v_sales_lines
    GROUP BY department_name, product_id
    HAVING sum(net_sales_amount) FILTER (WHERE is_recognized) > 0
)
SELECT department_name, count(*) AS products,
       round(percentile_cont(0.1) WITHIN GROUP (ORDER BY 100 * profit / revenue)::numeric, 2) AS p10_margin_pct,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY 100 * profit / revenue)::numeric, 2) AS median_margin_pct,
       round(percentile_cont(0.9) WITHIN GROUP (ORDER BY 100 * profit / revenue)::numeric, 2) AS p90_margin_pct,
       round(100 * sum(profit) / sum(revenue), 2) AS revenue_weighted_margin_pct
FROM product_margin
GROUP BY department_name
ORDER BY revenue_weighted_margin_pct DESC
