"""DataPulse BI dashboard — entry point (`streamlit run dashboard/app.py`)."""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
for p in (ROOT, ROOT.parent):  # dashboard modules + the etl package (config only)
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

st.set_page_config(page_title="DataPulse", page_icon="📊", layout="wide", initial_sidebar_state="expanded")

PAGES = {
    "Business intelligence": [
        st.Page("pages/executive.py", title="Executive Overview", icon=":material/insights:", default=True),
        st.Page("pages/sales.py", title="Sales Intelligence", icon=":material/trending_up:"),
        st.Page("pages/customers.py", title="Customer Intelligence", icon=":material/groups:"),
        st.Page("pages/products.py", title="Product Intelligence", icon=":material/inventory_2:"),
    ],
    "Data engineering": [
        st.Page("pages/etl_ops.py", title="ETL Operations", icon=":material/sync:"),
        st.Page("pages/data_quality.py", title="Data Quality", icon=":material/verified:"),
        st.Page("pages/performance_lab.py", title="SQL Performance Lab", icon=":material/speed:"),
        st.Page("pages/architecture.py", title="Architecture", icon=":material/account_tree:"),
    ],
}

with st.sidebar:
    st.markdown("## 📊 DataPulse")
    st.caption("Enterprise data warehouse · ETL · BI — synthetic INR e-commerce data")

st.navigation(PAGES).run()
