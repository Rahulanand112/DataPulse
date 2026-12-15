"""Turn data-layer failures into friendly error states instead of tracebacks."""

from __future__ import annotations

from contextlib import contextmanager

import streamlit as st
from queries.data import DataUnavailable


@contextmanager
def page_guard():
    try:
        yield
    except DataUnavailable as exc:
        st.error(str(exc), icon="🛑")
        st.caption("Start the stack with `docker compose up -d db` and load data with `datapulse demo`.")
        st.stop()
