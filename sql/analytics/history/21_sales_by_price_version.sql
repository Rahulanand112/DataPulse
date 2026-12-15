-- name: sales_by_price_version
-- title: Sales attributed to each historical product price version
-- category: history
-- objective: Show how volume and margin changed across a product's list-price versions (SCD2).
-- techniques: join facts to the SCD2 version valid at order time (via v_sales_lines), LEAD for next price, LAG for previous
-- params: min_versions:int=2
-- outputs: product_id, product_version, list_price, previous_list_price, next_list_price, units_sold, recognized_revenue, gross_margin_pct
WITH v AS (
    SELECT product_id, product_name, product_version, list_price_at_order AS list_price,
           sum(quantity) FILTER (WHERE is_recognized)            AS units_sold,
           sum(net_sales_amount) FILTER (WHERE is_recognized)    AS recognized_revenue,
           sum(gross_profit_amount) FILTER (WHERE is_recognized) AS gross_profit
    FROM marts.v_sales_lines
    GROUP BY product_id, product_name, product_version, list_price_at_order
), multi AS (
    SELECT product_id FROM marts.v_product_price_history GROUP BY product_id HAVING count(*) >= %(min_versions)s
)
SELECT v.product_id, v.product_name, v.product_version, v.list_price,
       lag(v.list_price)  OVER w AS previous_list_price,
       lead(v.list_price) OVER w AS next_list_price,
       v.units_sold, v.recognized_revenue,
       round(100 * v.gross_profit / nullif(v.recognized_revenue, 0), 2) AS gross_margin_pct
FROM v JOIN multi USING (product_id)
WINDOW w AS (PARTITION BY v.product_id ORDER BY v.product_version)
ORDER BY v.product_id, v.product_version
