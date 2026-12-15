"""Customer Intelligence — segments, top customers, repeat rate, cohorts, RFM, SCD2 history."""

import plotly.graph_objects as go
import streamlit as st
from components import ui
from components.guard import page_guard
from queries import data

ui.setup_page("Customer Intelligence", "Lifetime customer metrics from the customer summary materialized view "
              "(refreshed after every successful load). Sidebar date filters do not apply to lifetime metrics.")

SEGMENTS = ["Standard", "Premium", "Business"]

with page_guard():
    mix = data.segment_mix()
    rr = data.repeat_rate()
    if mix.empty:
        ui.empty_state("No customers loaded yet.")
        st.stop()
    r = rr.iloc[0]
    c = st.columns(4)
    with c[0]:
        ui.kpi("Customers", ui.fmt_int(mix.customers.sum()), None, "current dimension versions")
    with c[1]:
        ui.kpi("Purchasing customers", ui.fmt_int(r.purchasing), None, "≥ 1 completed order")
    with c[2]:
        ui.kpi("Repeat purchase rate", ui.fmt_pct(r.repeat_rate_pct), None, "≥ 2 completed orders ÷ purchasing")
    with c[3]:
        ui.kpi("Orders per purchasing customer", f"{float(r.avg_orders):.2f}", None, "lifetime average")

    left, right = st.columns(2)
    with left:
        m = ui.to_float(mix)
        fig = go.Figure()
        for i, (col, label) in enumerate((("customers", "Registered"), ("purchasing_customers", "Purchasing"),
                                          ("repeat_customers", "Repeat"))):
            fig.add_bar(x=m.current_segment, y=m[col], name=label, marker_color=ui.SERIES[i],
                        hovertemplate=f"{label}<br>%{{x}}: %{{y:,}}<extra></extra>")
        fig.update_layout(barmode="group", title="Customers by current segment", yaxis_title="customers")
        ui.figure(fig, 320)
    with right:
        rfm = ui.to_float(data.rfm_summary())
        if not rfm.empty:
            rfm = rfm.sort_values("revenue")
            fig = go.Figure(go.Bar(x=rfm.revenue, y=rfm.rfm_segment, orientation="h", marker_color=ui.SERIES[0],
                                   customdata=rfm[["customers", "avg_recency_days", "avg_frequency"]],
                                   text=[f"{int(c)} customers" for c in rfm.customers], textposition="auto",
                                   hovertemplate="%{y}<br>₹%{x:,.0f}<br>%{customdata[0]} customers<br>"
                                                 "recency %{customdata[1]} d · %{customdata[2]} orders<extra></extra>"))
            fig.update_layout(title="RFM segments by revenue (as of latest order date)", xaxis_title="INR")
            ui.figure(fig, 320)

    st.subheader("Cohort retention")
    max_offset = st.slider("Months since first purchase", 3, 24, 12, key="cohort_offset")
    co = ui.to_float(data.cohorts(max_offset))
    if co.empty:
        ui.empty_state("Not enough history for cohorts yet.", "")
    else:
        pivot = co.pivot_table(index="cohort_month", columns="months_since_first", values="retention_pct")
        sizes = co.groupby("cohort_month").cohort_customers.first()
        labels = [f"{d:%b %Y} (n={int(sizes[d])})" for d in pivot.index]
        fig = go.Figure(go.Heatmap(
            z=pivot.values, x=[f"M{int(c)}" for c in pivot.columns], y=labels, colorscale=ui.SEQUENTIAL,
            zmin=0, zmax=100, xgap=2, ygap=2, colorbar=dict(title="%", tickfont=dict(color=ui.INK_2)),
            hovertemplate="%{y}<br>%{x}: %{z:.1f}% active<extra></extra>"))
        fig.update_layout(title="Share of each acquisition cohort purchasing again N months later",
                          yaxis=dict(autorange="reversed"))
        ui.figure(fig, max(320, 18 * len(labels) + 80))
        st.caption("Denominator = customers whose first completed order fell in the cohort month. Months that are not "
                   "yet complete are excluded so recent retention is not understated. M0 is always 100%.")

    st.subheader("Top customers")
    c1, c2, c3 = st.columns([2, 1, 2])
    sort_label = c1.selectbox("Sort by", list(data.CUSTOMER_SORT), key="cust_sort")
    descending = c2.toggle("Descending", True, key="cust_desc")
    segs = c3.multiselect("Segments", SEGMENTS, key="cust_segs", placeholder="All segments")
    top = data.top_customers(sort_label, descending, segs, limit=500)
    st.dataframe(ui.paginate(top, "cust"), hide_index=True, use_container_width=True, column_config={
        "recognized_revenue": st.column_config.NumberColumn("Revenue (₹)", format="%.0f"),
        "gross_profit": st.column_config.NumberColumn("Gross profit (₹)", format="%.0f"),
        "avg_order_value": st.column_config.NumberColumn("AOV (₹)", format="%.0f"),
        "segment_versions": "SCD2 versions"})
    st.caption("Sorting is applied in SQL using a whitelisted column; at most 500 rows are fetched.")

    st.subheader("Historical customer changes (SCD Type 2)")
    left, right = st.columns([2, 3])
    with left:
        tr = data.segment_transitions()
        if tr.empty:
            st.caption("No segment changes recorded yet.")
        else:
            st.dataframe(tr, hide_index=True, use_container_width=True)
    with right:
        ids = data.customers_with_history()
        if ids:
            cid = st.selectbox("Customer with several versions", ids, key="cust_hist")
            h = data.customer_history(cid)
            st.dataframe(h, hide_index=True, use_container_width=True, column_config={
                "recognized_revenue": st.column_config.NumberColumn("Revenue in version (₹)", format="%.0f")})
            st.caption("Each version is valid for [effective_from, effective_to). Facts point to the version valid at "
                       "order time, so revenue stays with the segment the customer had when buying.")
