"""Executive Overview — headline KPIs, revenue trend, regional and category mix."""

import plotly.graph_objects as go
import streamlit as st
from components import ui
from components.filters import describe, sidebar_filters
from components.guard import page_guard
from queries import data

ui.setup_page("Executive Overview", "Recognized revenue = net sales of DELIVERED order lines (excl. shipping, INR). "
              "Growth compares with the preceding period of equal length.")

with page_guard():
    f = sidebar_filters()
    k = data.kpis(f)
    if k.empty or not k.loc[0, "total_orders"]:
        ui.empty_state("No orders match the current filters.", "Widen the date range or clear the filters.")
        st.stop()
    r = k.iloc[0]
    st.markdown(f'<span class="dp-chip">{describe(f)}</span>', unsafe_allow_html=True)
    st.write("")
    c = st.columns(5)
    with c[0]:
        ui.kpi("Recognized revenue", ui.fmt_inr_compact(r.recognized_revenue), r.revenue_growth_pct)
    with c[1]:
        ui.kpi("Gross profit", ui.fmt_inr_compact(r.gross_profit), None, f"{ui.fmt_pct(r.gross_margin_pct)} gross margin")
    with c[2]:
        ui.kpi("Completed orders", ui.fmt_int(r.completed_orders), r.order_growth_pct,
               "orders placed vs previous")
    with c[3]:
        ui.kpi("Average order value", ui.fmt_inr(r.avg_order_value), None, "per completed order")
    with c[4]:
        ui.kpi("Customers", ui.fmt_int(r.unique_customers), None, f"{ui.fmt_int(r.units_sold)} units sold")
    st.caption(f"{ui.fmt_int(r.total_orders)} orders placed · {ui.fmt_int(r.cancelled_orders)} cancelled · "
               f"{ui.fmt_int(r.refunded_orders)} refunded (excluded from recognized revenue). "
               f"Previous period revenue: {ui.fmt_inr_compact(r.prev_recognized_revenue)}.")

    left, right = st.columns([3, 2])
    with left:
        days = (f["end"] - f["start"]).days
        grain = "day" if days <= 62 else "week" if days <= 180 else "month"
        t = ui.to_float(data.trend(f, grain))
        fig = go.Figure()
        fig.add_bar(x=t.period_start, y=t.recognized_revenue, name="Recognized revenue", marker_color=ui.SERIES[0],
                    hovertemplate="%{x|%d %b %Y}<br>₹%{y:,.0f}<extra></extra>")
        fig.add_scatter(x=t.period_start, y=t.rolling_avg_revenue, name="Rolling average", mode="lines",
                        line=dict(color=ui.SERIES[1], width=2), hovertemplate="₹%{y:,.0f}<extra>rolling avg</extra>")
        fig.update_layout(title=f"Recognized revenue by {grain}", yaxis_title="INR", hovermode="x unified")
        ui.figure(fig)
    with right:
        b = ui.to_float(data.breakdown(f, "region")).sort_values("recognized_revenue")
        fig = go.Figure(go.Bar(x=b.recognized_revenue, y=b.dimension_value, orientation="h", marker_color=ui.SERIES[0],
                               text=[ui.fmt_inr_compact(v) for v in b.recognized_revenue], textposition="outside",
                               hovertemplate="%{y}<br>₹%{x:,.0f}<extra></extra>"))
        fig.update_layout(title="Revenue by region", xaxis_title="INR", margin=dict(r=60))
        ui.figure(fig)

    left, right = st.columns([2, 3])
    with left:
        d = ui.to_float(data.breakdown(f, "department")).sort_values("recognized_revenue")
        fig = go.Figure(go.Bar(x=d.revenue_share_pct, y=d.dimension_value, orientation="h", marker_color=ui.SERIES[2],
                               text=[f"{v:.1f}%" for v in d.revenue_share_pct], textposition="outside",
                               hovertemplate="%{y}<br>%{x:.1f}% of revenue<extra></extra>"))
        fig.update_layout(title="Category (department) share of revenue", xaxis_title="share of recognized revenue (%)",
                          margin=dict(r=50))
        ui.figure(fig)
    with right:
        ch = data.breakdown(f, "channel")
        st.markdown("**Channel summary**")
        st.dataframe(
            ch.rename(columns={"dimension_value": "Channel"}), hide_index=True, use_container_width=True,
            column_config={
                "recognized_revenue": st.column_config.NumberColumn("Revenue (₹)", format="%.0f"),
                "gross_profit": st.column_config.NumberColumn("Gross profit (₹)", format="%.0f"),
                "gross_margin_pct": st.column_config.NumberColumn("Margin %", format="%.1f"),
                "revenue_share_pct": st.column_config.ProgressColumn("Share %", format="%.1f", min_value=0, max_value=100),
                "completed_orders": "Orders", "units_sold": "Units", "customers": "Customers"})
        fr = data.freshness()
        if not fr.empty:
            x = fr.iloc[0]
            st.caption(f"Data as of batch **{x.last_published_batch}** (source extracted {x.source_extracted_at:%d %b %Y %H:%M} UTC). "
                       f"Materialized views refreshed {x.marts_refreshed_at:%d %b %Y %H:%M} UTC — not real-time.")
