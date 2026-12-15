CREATE INDEX bx_fact_date_status ON bench.fact_sales (order_date_key, status_code) INCLUDE (product_key, net_sales_amount);
VACUUM (ANALYZE) bench.fact_sales;
