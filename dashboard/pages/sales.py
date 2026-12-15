"""Sales Intelligence — trends at several grains, growth, channels, regions, seasonality."""

import plotly.graph_objects as go
import streamlit as st
from components import ui
from components.filters import describe, sidebar_filters
from components.guard import page_guard
from queries import data

ui.setup_page("Sales Intelligence", "Trends, growth and mix of recognized revenue. All charts honour the sidebar filters "
              "unless marked 'all history'.")

with page_guard():
    f = sidebar_filters()
    st.markdown(f'<span class="dp-chip">{describe(f)}</span>', unsafe_allow_html=True)

    c1, c2 = st.columns([1, 3])
    grain_label = c1.segmented_control("Grain", list(data.TREND_GRAINS), default="Monthly", key="sales_grain") or "Monthly"
    t = ui.to_float(data.trend(f, data.TREND_GRAINS[grain_label]))
    if t.empty or t.recognized_revenue.sum() == 0:
        ui.empty_state("No recognized revenue for these filters.", "Widen the date range or clear the filters.")
        st.stop()
    roll = "7-period" if grain_label == "Daily" else "3-period"
    fig = go.Figure()
    fig.add_scatter(x=t.period_start, y=t.recognized_revenue, name="Recognized revenue", mode="lines",
                    line=dict(color=ui.SERIES[0], width=2), hovertemplate="₹%{y:,.0f}<extra>revenue</extra>")
    fig.add_scatter(x=t.period_start, y=t.rolling_avg_revenue, name=f"{roll} rolling average", mode="lines",
                    line=dict(color=ui.SERIES[1], width=2, dash="dot"), hovertemplate="₹%{y:,.0f}<extra>rolling</extra>")
    fig.update_layout(title=f"{grain_label} recognized revenue", yaxis_title="INR", hovermode="x unified")
    ui.figure(fig, 360)

    left, right = st.columns(2)
    with left:
        g = t.dropna(subset=["growth_pct"])
        colors = [ui.SERIES[5] if v >= 0 else ui.SERIES[7] for v in g.growth_pct]
        fig = go.Figure(go.Bar(x=g.period_start, y=g.growth_pct, marker_color=colors,
                               hovertemplate="%{x|%d %b %Y}<br>%{y:+.1f}%<extra></extra>"))
        fig.update_layout(title=f"Period-over-period revenue growth ({grain_label.lower()})", yaxis_title="growth (%)")
        ui.figure(fig, 300)
        st.caption("Green = growth, red = decline; the sign is also shown in the tooltip.")
    with right:
        fig = go.Figure(go.Scatter(x=t.period_start, y=t.running_revenue, mode="lines", fill="tozeroy",
                                   line=dict(color=ui.SERIES[0], width=2), fillcolor="rgba(51,140,237,0.15)",
                                   hovertemplate="%{x|%d %b %Y}<br>₹%{y:,.0f}<extra>cumulative</extra>"))
        fig.update_layout(title="Running (cumulative) recognized revenue in the period", yaxis_title="INR")
        ui.figure(fig, 300)

    st.subheader("Channel comparison")
    mc = ui.to_float(data.monthly_by_channel(f))
    if not mc.empty:
        order = mc.groupby("channel_name").recognized_revenue.sum().sort_values(ascending=False).index.tolist()
        all_channels = data.filter_options()["channels"]  # stable colour per channel, independent of filter
        fig = go.Figure()
        for ch in order:
            sub = mc[mc.channel_name == ch]
            fig.add_bar(x=sub.month_start, y=sub.recognized_revenue, name=ch,
                        marker_color=ui.SERIES[all_channels.index(ch) % len(ui.SERIES)],
                        marker_line=dict(color="#0B1220", width=1.5),
                        hovertemplate=f"{ch}<br>%{{x|%b %Y}}<br>₹%{{y:,.0f}}<extra></extra>")
        fig.update_layout(barmode="stack", title="Monthly recognized revenue by channel", yaxis_title="INR",
                          hovermode="x unified")
        ui.figure(fig, 360)

    st.subheader("Breakdown")
    dim_label = st.selectbox("Break down by", list(data.BREAKDOWN_DIMENSIONS), index=1, key="sales_dim")
    b = data.breakdown(f, data.BREAKDOWN_DIMENSIONS[dim_label])
    st.dataframe(
        b.rename(columns={"dimension_value": dim_label}), hide_index=True, use_container_width=True,
        column_config={
            "recognized_revenue": st.column_config.NumberColumn("Revenue (₹)", format="%.0f"),
            "gross_profit": st.column_config.NumberColumn("Gross profit (₹)", format="%.0f"),
            "gross_margin_pct": st.column_config.NumberColumn("Margin %", format="%.1f"),
            "revenue_share_pct": st.column_config.ProgressColumn("Share %", format="%.1f", min_value=0, max_value=100),
            "completed_orders": "Orders", "units_sold": "Units", "customers": "Customers"})

    left, right = st.columns(2)
    with left:
        s = ui.to_float(data.seasonality())
        if not s.empty:
            fig = go.Figure(go.Bar(x=s.month_name, y=s.seasonal_index, marker_color=ui.SERIES[2],
                                   hovertemplate="%{x}<br>index %{y:.2f}<extra></extra>"))
            fig.add_hline(y=1, line=dict(color=ui.AXIS, dash="dash", width=1))
            fig.update_layout(title="Seasonal index by calendar month (all history)", yaxis_title="index (1 = average month)")
            ui.figure(fig, 300)
            st.caption("Average monthly revenue for each calendar month ÷ average month. Complete months only.")
    with right:
        w = ui.to_float(data.weekday_pattern(f))
        if not w.empty:
            fig = go.Figure(go.Bar(x=w.day_name, y=w.avg_daily_revenue,
                                   marker_color=[ui.SERIES[3] if x else ui.SERIES[0] for x in w.is_weekend],
                                   hovertemplate="%{x}<br>₹%{y:,.0f} per day<extra></extra>"))
            fig.update_layout(title="Average daily revenue by weekday", yaxis_title="INR per day")
            ui.figure(fig, 300)
            st.caption("Weekend days are shown in amber. Days without sales count as zero.")
