"""Product Intelligence — best sellers, categories, margins, price history, suppliers, discounts."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from components import ui
from components.filters import describe, sidebar_filters
from components.guard import page_guard
from queries import data

ui.setup_page("Product Intelligence", "Category and top-product charts follow the sidebar filters; catalogue tables "
              "are lifetime figures from the product summary materialized view.")

with page_guard():
    f = sidebar_filters()
    st.markdown(f'<span class="dp-chip">{describe(f)}</span>', unsafe_allow_html=True)

    left, right = st.columns(2)
    with left:
        cat = ui.to_float(data.breakdown(f, "category")).sort_values("recognized_revenue").tail(15)
        if cat.empty:
            ui.empty_state("No sales for these filters.", "")
        else:
            fig = go.Figure(go.Bar(x=cat.recognized_revenue, y=cat.dimension_value, orientation="h",
                                   marker_color=ui.SERIES[0], hovertemplate="%{y}<br>₹%{x:,.0f}<extra></extra>"))
            fig.update_layout(title="Revenue by category (top 15)", xaxis_title="INR")
            ui.figure(fig, 420)
    with right:
        dep = ui.to_float(data.breakdown(f, "department")).sort_values("gross_margin_pct")
        if not dep.empty:
            fig = go.Figure(go.Bar(x=dep.gross_margin_pct, y=dep.dimension_value, orientation="h",
                                   marker_color=ui.SERIES[2], text=[f"{v:.1f}%" for v in dep.gross_margin_pct],
                                   textposition="outside", hovertemplate="%{y}<br>margin %{x:.1f}%<extra></extra>"))
            fig.update_layout(title="Gross margin by department", xaxis_title="gross margin (%)", margin=dict(r=50))
            ui.figure(fig, 420)

    st.subheader("Product catalogue performance")
    c1, c2 = st.columns([2, 1])
    sort_label = c1.selectbox("Sort by", list(data.PRODUCT_SORT), key="prod_sort")
    descending = c2.toggle("Descending", True, key="prod_desc")
    prods = data.product_table(sort_label, descending, f["departments"], limit=500)
    st.dataframe(ui.paginate(prods, "prod"), hide_index=True, use_container_width=True, column_config={
        "current_list_price": st.column_config.NumberColumn("List price (₹)", format="%.0f"),
        "recognized_revenue": st.column_config.NumberColumn("Revenue (₹)", format="%.0f"),
        "gross_profit": st.column_config.NumberColumn("Gross profit (₹)", format="%.0f"),
        "gross_margin_pct": st.column_config.NumberColumn("Margin %", format="%.1f"),
        "discount_pct": st.column_config.NumberColumn("Discount %", format="%.1f"),
        "price_versions": "Price versions", "revenue_rank": "Rank"})
    st.caption("Department filter from the sidebar applies here. Lifetime figures.")

    st.subheader("Product price history (SCD Type 2)")
    ph = data.products_with_price_history()
    if ph.empty:
        st.caption("No product has more than one price version yet.")
    else:
        labels = {f"{r.product_id} — {r.product_name} ({r.versions} versions)": r.product_id for r in ph.itertuples()}
        pick = st.selectbox("Product", list(labels), key="price_prod")
        h = ui.to_float(data.price_history(labels[pick]))
        # extend the current version to the latest data date so the last step is visible
        _, latest = data.date_bounds()
        ext = h.tail(1).copy()
        ext["effective_from"] = pd.Timestamp(latest, tz="UTC")
        hx = pd.concat([h, ext], ignore_index=True)
        x = list(h.effective_from) + [h.effective_from.max()]
        fig = go.Figure()
        for i, (col, label) in enumerate((("list_price", "List price"), ("unit_cost", "Unit cost"))):
            fig.add_scatter(x=hx.effective_from, y=hx[col], name=label, mode="lines", line_shape="hv",
                            line=dict(color=ui.SERIES[i], width=2),
                            hovertemplate=f"{label}<br>from %{{x|%d %b %Y}}<br>₹%{{y:,.2f}}<extra></extra>")
        fig.update_layout(title="List price and unit cost by version (step = effective from)", yaxis_title="INR",
                          hovermode="x unified")
        ui.figure(fig, 320)
        st.dataframe(h[["version", "list_price", "unit_cost", "list_margin_pct", "price_change_pct", "effective_from",
                        "effective_to", "is_current"]], hide_index=True, use_container_width=True)

    left, right = st.columns(2)
    with left:
        st.subheader("Supplier performance")
        st.dataframe(data.supplier_performance(), hide_index=True, use_container_width=True, column_config={
            "recognized_revenue": st.column_config.NumberColumn("Revenue (₹)", format="%.0f"),
            "gross_profit": st.column_config.NumberColumn("Gross profit (₹)", format="%.0f"),
            "gross_margin_pct": st.column_config.NumberColumn("Margin %", format="%.1f")})
    with right:
        st.subheader("Discount depth summary")
        db = ui.to_float(data.discount_bands())
        if not db.empty:
            fig = go.Figure(go.Bar(x=db.discount_band, y=db.gross_margin_pct, marker_color=ui.SERIES[0],
                                   customdata=db[["order_lines", "avg_units_per_line"]],
                                   hovertemplate="%{x}<br>margin %{y:.1f}%<br>%{customdata[0]:,} lines · "
                                                 "%{customdata[1]:.2f} units/line<extra></extra>"))
            fig.update_layout(title="Gross margin by discount band", yaxis_title="gross margin (%)")
            ui.figure(fig, 300)
            st.caption("Descriptive only — differences between bands are associations, not evidence that "
                       "discounts cause them.")
