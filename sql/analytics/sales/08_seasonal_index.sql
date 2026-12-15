-- name: seasonal_index
-- title: Seasonal index by calendar month
-- category: sales
-- objective: Quantify seasonality: average revenue of each calendar month relative to the average month.
-- techniques: CTE, aggregation over complete months only, window AVG over the whole result for the index
-- params: (none)
-- outputs: month_no, month_name, months_observed, avg_monthly_revenue, seasonal_index
WITH monthly AS (
    SELECT month_start, sum(net_sales_amount) FILTER (WHERE is_recognized) AS revenue
    FROM marts.v_sales_lines
    GROUP BY month_start
    -- exclude the latest month if it is not complete (data freshness guard)
    HAVING month_start < date_trunc('month', (SELECT max(order_date) FROM marts.v_sales_lines) + 1)
)
SELECT extract(month FROM month_start)::int AS month_no, to_char(month_start, 'Mon') AS month_name,
       count(*) AS months_observed, round(avg(revenue), 2) AS avg_monthly_revenue,
       round(avg(revenue) / avg(avg(revenue)) OVER (), 3) AS seasonal_index
FROM monthly
GROUP BY 1, 2
ORDER BY 1
