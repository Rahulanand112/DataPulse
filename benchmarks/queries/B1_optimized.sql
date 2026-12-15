SELECT sum(f.net_sales_amount) AS revenue, count(DISTINCT f.order_id) AS orders, sum(f.quantity) AS units
FROM bench.fact_sales f
WHERE f.order_date_key BETWEEN 20260301 AND 20260331 AND f.status_code = 'DELIVERED';
