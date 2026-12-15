CREATE INDEX bx_fact_customer ON bench.fact_sales (customer_key);
CREATE INDEX bx_dim_customer_id ON bench.dim_customer (customer_id);
ANALYZE bench.fact_sales;
ANALYZE bench.dim_customer;
