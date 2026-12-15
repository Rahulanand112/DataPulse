SELECT p.department_name, p.category_name, sum(f.net_sales_amount) AS revenue
FROM bench.fact_sales f
JOIN bench.dim_product p ON p.product_key = f.product_key
WHERE f.order_date_key BETWEEN 20260101 AND 20260331 AND f.status_code = 'DELIVERED'
GROUP BY p.department_name, p.category_name
ORDER BY revenue DESC, p.category_name;
