-- name: top_products_per_department
-- title: Top-N products per department by recognized revenue
-- category: product
-- objective: Best sellers inside each department, avoiding a single department dominating a global top list.
-- techniques: CTE, ROW_NUMBER() partitioned by department (top-N-per-group), filter on window output
-- params: start_date:date=2025-07-01, end_date:date=2026-07-01, per_department:int=3
-- outputs: department_name, rank_in_department, product_id, product_name, units_sold, recognized_revenue, gross_margin_pct
WITH product_sales AS (
    SELECT department_name, product_id, max(product_name) AS product_name,
           sum(quantity) FILTER (WHERE is_recognized)            AS units_sold,
           sum(net_sales_amount) FILTER (WHERE is_recognized)    AS recognized_revenue,
           sum(gross_profit_amount) FILTER (WHERE is_recognized) AS gross_profit
    FROM marts.v_sales_lines
    WHERE order_date >= %(start_date)s AND order_date < %(end_date)s
    GROUP BY department_name, product_id
    HAVING sum(net_sales_amount) FILTER (WHERE is_recognized) > 0
), ranked AS (
    SELECT *, row_number() OVER (PARTITION BY department_name ORDER BY recognized_revenue DESC, product_id) AS rank_in_department
    FROM product_sales
)
SELECT department_name, rank_in_department, product_id, product_name, units_sold, recognized_revenue,
       round(100 * gross_profit / nullif(recognized_revenue, 0), 2) AS gross_margin_pct
FROM ranked
WHERE rank_in_department <= %(per_department)s
ORDER BY department_name, rank_in_department
