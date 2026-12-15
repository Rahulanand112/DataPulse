"""Global sidebar filters. Values feed bind parameters of marts functions (never string-built SQL)."""

from __future__ import annotations

from datetime import timedelta

import streamlit as st
from queries import data


def sidebar_filters(show_dimensions: bool = True) -> dict:
    lo, hi = data.date_bounds()
    default_start, default_end = data.default_range(lo, hi)
    opts = data.filter_options()
    with st.sidebar:
        st.markdown("### Filters")
        picked = st.date_input("Order date range", value=(default_start, default_end - timedelta(days=1)),
                               min_value=lo, max_value=hi, key="f_dates", format="YYYY-MM-DD")
        start, end_incl = (picked if isinstance(picked, tuple) and len(picked) == 2 else (default_start, hi))
        regions = channels = departments = []
        if show_dimensions:
            regions = st.multiselect("Region", opts["regions"], key="f_regions", placeholder="All regions")
            channels = st.multiselect("Sales channel", opts["channels"], key="f_channels", placeholder="All channels")
            departments = st.multiselect("Department", opts["departments"], key="f_departments",
                                         placeholder="All departments")
        st.caption(f"Data available {lo:%d %b %Y} – {hi:%d %b %Y}. Dates are IST; the end date is inclusive.")
    return {"start": start, "end": end_incl + timedelta(days=1), "regions": regions, "channels": channels,
            "departments": departments}


def describe(f: dict) -> str:
    parts = [f"{f['start']:%d %b %Y} – {(f['end'] - timedelta(days=1)):%d %b %Y}"]
    for key, label in (("regions", "regions"), ("channels", "channels"), ("departments", "departments")):
        if f[key]:
            parts.append(f"{len(f[key])} {label}")
    return " · ".join(parts)


def period_days(f: dict) -> int:
    return (f["end"] - f["start"]).days



