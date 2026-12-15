CREATE MATERIALIZED VIEW bench.mv_region_month AS
SELECT d.month_start, r.region_name, sum(f.net_sales_amount) AS revenue
FROM bench.fact_sales f
JOIN bench.dim_date d ON d.date_key = f.order_date_key
JOIN bench.dim_region r ON r.region_key = f.region_key
WHERE f.status_code = 'DELIVERED'
GROUP BY d.month_start, r.region_name;
CREATE UNIQUE INDEX bx_mv_region_month ON bench.mv_region_month (month_start, region_name);
ANALYZE bench.mv_region_month;
