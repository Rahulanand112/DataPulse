SELECT f.order_id, f.order_ts, p.product_name, f.quantity, f.net_sales_amount, f.status_code
FROM bench.fact_sales f
JOIN bench.dim_customer c ON c.customer_key = f.customer_key
JOIN bench.dim_product p ON p.product_key = f.product_key
WHERE c.customer_id = 'C002103'
ORDER BY f.order_ts DESC, f.order_item_id;
