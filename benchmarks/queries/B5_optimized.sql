SELECT count(DISTINCT f.order_id) AS orders, sum(f.net_sales_amount) AS revenue
FROM bench.fact_sales f
WHERE f.order_date_key BETWEEN 20260601 AND 20260630
  AND f.status_code = 'DELIVERED';
