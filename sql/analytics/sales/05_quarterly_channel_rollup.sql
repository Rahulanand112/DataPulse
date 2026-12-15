-- name: quarterly_channel_rollup
-- title: Quarterly revenue by channel with subtotals and grand total
-- category: sales
-- objective: Compare channels quarter by quarter, including per-quarter and overall totals in one result.
-- techniques: GROUP BY ROLLUP, GROUPING() to label subtotal rows, FILTER aggregates
-- params: start_date:date=2025-01-01, end_date:date=2026-07-01
-- outputs: quarter_label, channel_name, completed_orders, recognized_revenue, gross_profit, row_type
SELECT CASE WHEN grouping(year, quarter) = 1 THEN 'ALL' ELSE year || '-Q' || quarter END AS quarter_label,
       CASE WHEN grouping(channel_name) = 1 THEN 'All channels' ELSE channel_name END AS channel_name,
       count(DISTINCT order_id) FILTER (WHERE is_recognized)            AS completed_orders,
       coalesce(sum(net_sales_amount) FILTER (WHERE is_recognized), 0)    AS recognized_revenue,
       coalesce(sum(gross_profit_amount) FILTER (WHERE is_recognized), 0) AS gross_profit,
       CASE WHEN grouping(year, quarter) = 1 THEN 'grand total'
            WHEN grouping(channel_name) = 1 THEN 'quarter subtotal' ELSE 'detail' END AS row_type
FROM marts.v_sales_lines
WHERE order_date >= %(start_date)s AND order_date < %(end_date)s
GROUP BY ROLLUP ((year, quarter), channel_name)
ORDER BY grouping(year, quarter), year, quarter, grouping(channel_name), recognized_revenue DESC
