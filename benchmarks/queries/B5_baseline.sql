SELECT count(DISTINCT f.order_id) AS orders, sum(f.net_sales_amount) AS revenue
FROM bench.fact_sales f
WHERE date_trunc('month', f.order_ts AT TIME ZONE 'Asia/Kolkata') = DATE '2026-06-01'
  AND f.status_code = 'DELIVERED';
