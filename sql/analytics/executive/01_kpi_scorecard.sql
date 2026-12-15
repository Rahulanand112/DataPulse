-- name: kpi_scorecard
-- title: Executive KPI scorecard with period-over-period growth
-- category: executive
-- objective: Headline KPIs for a date range (both ends inclusive) compared with the preceding period of equal length.
-- techniques: set-returning SQL function, CTE, FILTER aggregates, division-by-zero protection (inside marts.fn_kpi_summary)
-- params: start_date:date=2026-01-01, end_date:date=2026-06-30
-- outputs: recognized_revenue, gross_profit, gross_margin_pct, avg_order_value, completed_orders, unique_customers, order_growth_pct, revenue_growth_pct
SELECT period_start, period_end, total_orders, completed_orders, cancelled_orders, refunded_orders,
       recognized_revenue, gross_profit, gross_margin_pct, avg_order_value, unique_customers, units_sold,
       prev_recognized_revenue, order_growth_pct, revenue_growth_pct
FROM marts.fn_kpi_summary(%(start_date)s, %(end_date)s)
