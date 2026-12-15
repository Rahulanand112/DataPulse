-- =============================================================================
-- Parameterised metric functions used by the dashboard
-- =============================================================================
-- Filters are passed as bind parameters (never concatenated). NULL array = no
-- filter. Department filter semantics: only lines of the selected departments
-- are counted, so an order is counted if it contains at least one such line.
-- Date bounds are INCLUSIVE: p_start <= order_date <= p_end (IST calendar dates).
-- SECURITY INVOKER (default): the reader role needs only SELECT on marts views.

DROP FUNCTION IF EXISTS marts.fn_kpi_summary(date, date, text[], text[], text[]);
DROP FUNCTION IF EXISTS marts.fn_sales_trend(date, date, text, text[], text[], text[]);
DROP FUNCTION IF EXISTS marts.fn_sales_breakdown(date, date, text, text[], text[], text[]);

-- Executive KPIs for a period plus the immediately preceding period of equal length.
CREATE FUNCTION marts.fn_kpi_summary(
    p_start date, p_end date,
    p_regions text[] DEFAULT NULL, p_channels text[] DEFAULT NULL, p_departments text[] DEFAULT NULL)
RETURNS TABLE (
    period_start date, period_end date,
    total_orders bigint, completed_orders bigint, cancelled_orders bigint, refunded_orders bigint,
    recognized_revenue numeric, gross_profit numeric, gross_margin_pct numeric, avg_order_value numeric,
    unique_customers bigint, units_sold bigint, discount_total numeric,
    prev_total_orders bigint, prev_recognized_revenue numeric,
    order_growth_pct numeric, revenue_growth_pct numeric)
LANGUAGE sql STABLE AS
$$
    WITH bounds AS (
        SELECT 'cur' AS period, p_start AS s, p_end AS e
        UNION ALL
        SELECT 'prev', p_start - (p_end - p_start + 1), p_start - 1
    ),
    agg AS (
        SELECT b.period,
               count(DISTINCT l.order_id) AS total_orders,
               count(DISTINCT l.order_id) FILTER (WHERE l.is_recognized) AS completed_orders,
               count(DISTINCT l.order_id) FILTER (WHERE l.status_code = 'CANCELLED') AS cancelled_orders,
               count(DISTINCT l.order_id) FILTER (WHERE l.status_code = 'REFUNDED') AS refunded_orders,
               coalesce(sum(l.net_sales_amount) FILTER (WHERE l.is_recognized), 0) AS revenue,
               coalesce(sum(l.gross_profit_amount) FILTER (WHERE l.is_recognized), 0) AS profit,
               count(DISTINCT l.customer_id) FILTER (WHERE l.is_recognized) AS customers,
               coalesce(sum(l.quantity) FILTER (WHERE l.is_recognized), 0)::bigint AS units,
               coalesce(sum(l.discount_amount) FILTER (WHERE l.is_recognized), 0) AS discounts
        FROM bounds b
        LEFT JOIN marts.v_sales_lines l
               ON l.order_date BETWEEN b.s AND b.e
              AND (p_regions IS NULL OR l.region_name = ANY (p_regions))
              AND (p_channels IS NULL OR l.channel_name = ANY (p_channels))
              AND (p_departments IS NULL OR l.department_name = ANY (p_departments))
        GROUP BY b.period
    )
    SELECT p_start, p_end,
           c.total_orders, c.completed_orders, c.cancelled_orders, c.refunded_orders,
           round(c.revenue, 2), round(c.profit, 2),
           round(100 * c.profit / nullif(c.revenue, 0), 2),
           round(c.revenue / nullif(c.completed_orders, 0), 2),
           c.customers, c.units, round(c.discounts, 2),
           p.total_orders, round(p.revenue, 2),
           round(100.0 * (c.total_orders - p.total_orders) / nullif(p.total_orders, 0), 2),
           round(100 * (c.revenue - p.revenue) / nullif(p.revenue, 0), 2)
    FROM agg c JOIN agg p ON c.period = 'cur' AND p.period = 'prev'
$$;

-- Revenue trend at day/week/month/quarter grain with gap filling, growth vs the
-- previous period, running total and a rolling average (7 periods for days,
-- 3 periods otherwise). An unsupported grain returns no rows.
CREATE FUNCTION marts.fn_sales_trend(
    p_start date, p_end date, p_grain text DEFAULT 'month',
    p_regions text[] DEFAULT NULL, p_channels text[] DEFAULT NULL, p_departments text[] DEFAULT NULL)
RETURNS TABLE (
    period_start date, total_orders bigint, completed_orders bigint, recognized_revenue numeric,
    gross_profit numeric, units_sold bigint, avg_order_value numeric, growth_pct numeric,
    running_revenue numeric, rolling_avg_revenue numeric)
LANGUAGE sql STABLE AS
$$
    WITH periods AS (
        SELECT DISTINCT date_trunc(p_grain, c.full_date)::date AS period_start
        FROM marts.v_calendar c
        WHERE c.full_date BETWEEN p_start AND p_end
          AND p_grain IN ('day', 'week', 'month', 'quarter', 'year')
    ),
    agg AS (
        SELECT date_trunc(p_grain, l.order_date)::date AS period_start,
               count(DISTINCT l.order_id) AS total_orders,
               count(DISTINCT l.order_id) FILTER (WHERE l.is_recognized) AS completed_orders,
               coalesce(sum(l.net_sales_amount) FILTER (WHERE l.is_recognized), 0) AS revenue,
               coalesce(sum(l.gross_profit_amount) FILTER (WHERE l.is_recognized), 0) AS profit,
               coalesce(sum(l.quantity) FILTER (WHERE l.is_recognized), 0)::bigint AS units
        FROM marts.v_sales_lines l
        WHERE l.order_date BETWEEN p_start AND p_end
          AND p_grain IN ('day', 'week', 'month', 'quarter', 'year')
          AND (p_regions IS NULL OR l.region_name = ANY (p_regions))
          AND (p_channels IS NULL OR l.channel_name = ANY (p_channels))
          AND (p_departments IS NULL OR l.department_name = ANY (p_departments))
        GROUP BY 1
    ),
    filled AS (
        SELECT p.period_start,
               coalesce(a.total_orders, 0) AS total_orders,
               coalesce(a.completed_orders, 0) AS completed_orders,
               coalesce(a.revenue, 0) AS revenue,
               coalesce(a.profit, 0) AS profit,
               coalesce(a.units, 0) AS units
        FROM periods p LEFT JOIN agg a USING (period_start)
    )
    SELECT f.period_start, f.total_orders, f.completed_orders, round(f.revenue, 2), round(f.profit, 2), f.units,
           round(f.revenue / nullif(f.completed_orders, 0), 2),
           round(100 * (f.revenue - lag(f.revenue) OVER w) / nullif(lag(f.revenue) OVER w, 0), 2),
           sum(f.revenue) OVER (ORDER BY f.period_start ROWS UNBOUNDED PRECEDING),
           round(CASE WHEN p_grain = 'day'
                      THEN avg(f.revenue) OVER (ORDER BY f.period_start ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)
                      ELSE avg(f.revenue) OVER (ORDER BY f.period_start ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)
                 END, 2)
    FROM filled f
    WINDOW w AS (ORDER BY f.period_start)
    ORDER BY f.period_start
$$;

-- Breakdown of recognized sales by a whitelisted dimension. The dimension is
-- chosen with CASE (not dynamic SQL); unknown values return no rows.
CREATE FUNCTION marts.fn_sales_breakdown(
    p_start date, p_end date, p_dimension text,
    p_regions text[] DEFAULT NULL, p_channels text[] DEFAULT NULL, p_departments text[] DEFAULT NULL)
RETURNS TABLE (
    dimension_value text, completed_orders bigint, recognized_revenue numeric, gross_profit numeric,
    gross_margin_pct numeric, units_sold bigint, customers bigint, revenue_share_pct numeric)
LANGUAGE sql STABLE AS
$$
    WITH tagged AS (
        SELECT CASE p_dimension
                   WHEN 'region'     THEN l.region_name
                   WHEN 'state'      THEN l.state_name
                   WHEN 'channel'    THEN l.channel_name
                   WHEN 'channel_category' THEN l.channel_category
                   WHEN 'department' THEN l.department_name
                   WHEN 'category'   THEN l.category_name
                   WHEN 'segment'    THEN l.customer_segment_at_order
                   WHEN 'supplier'   THEN l.supplier_name
               END AS dimension_value,
               l.*
        FROM marts.v_sales_lines l
        WHERE l.is_recognized
          AND l.order_date BETWEEN p_start AND p_end
          AND p_dimension IN ('region', 'state', 'channel', 'channel_category', 'department', 'category', 'segment', 'supplier')
          AND (p_regions IS NULL OR l.region_name = ANY (p_regions))
          AND (p_channels IS NULL OR l.channel_name = ANY (p_channels))
          AND (p_departments IS NULL OR l.department_name = ANY (p_departments))
    )
    SELECT dimension_value,
           count(DISTINCT order_id),
           round(sum(net_sales_amount), 2),
           round(sum(gross_profit_amount), 2),
           round(100 * sum(gross_profit_amount) / nullif(sum(net_sales_amount), 0), 2),
           sum(quantity)::bigint,
           count(DISTINCT customer_id),
           round(100 * sum(net_sales_amount) / nullif(sum(sum(net_sales_amount)) OVER (), 0), 2)
    FROM tagged
    GROUP BY dimension_value
    ORDER BY 3 DESC
$$;
