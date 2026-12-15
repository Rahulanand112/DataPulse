-- name: discount_impact
-- title: Discount depth vs basket size and margin (descriptive)
-- category: product
-- objective: Summarise how order lines with different discount depths differ in size and margin.
-- techniques: CASE bucketing, conditional aggregation, ordered output via a band sort key
-- params: (none)
-- outputs: discount_band, order_lines, avg_units_per_line, recognized_revenue, gross_margin_pct
-- notes: descriptive association only; this does not show that discounts cause the differences.
WITH lines AS (
    SELECT *, 100 * discount_amount / nullif(gross_sales_amount, 0) AS discount_rate
    FROM marts.v_sales_lines
    WHERE is_recognized
)
SELECT CASE WHEN discount_rate IS NULL OR discount_rate = 0 THEN 'No discount'
            WHEN discount_rate < 5 THEN '0-5'
            WHEN discount_rate < 10 THEN '5-10'
            WHEN discount_rate < 20 THEN '10-20'
            ELSE '20+' END AS discount_band,
       count(*) AS order_lines,
       round(avg(quantity), 2) AS avg_units_per_line,
       sum(net_sales_amount) AS recognized_revenue,
       round(100 * sum(gross_profit_amount) / nullif(sum(net_sales_amount), 0), 2) AS gross_margin_pct,
       min(coalesce(discount_rate, 0)) AS band_sort
FROM lines
GROUP BY 1
ORDER BY band_sort
