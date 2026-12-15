CREATE INDEX bx_fact_date ON bench.fact_sales (order_date_key) INCLUDE (status_code, net_sales_amount, quantity, order_id);
VACUUM (ANALYZE) bench.fact_sales;
