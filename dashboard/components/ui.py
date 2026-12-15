"""Shared look & feel: CSS, KPI tiles, Plotly theme, INR formatting, empty/error states."""

from __future__ import annotations

import html
from decimal import Decimal

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
import streamlit as st

# Categorical slots validated (dataviz validator, dark mode, surface #111A2E): fixed order, never cycled.
SERIES = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]
SEQUENTIAL = ["#0e3d7e", "#0f4a96", "#1757ac", "#2370cd", "#338ced", "#6aabf1", "#9dc8f7", "#cce3fd"]
STATUS = {"good": "#0aac23", "warning": "#fbb315", "serious": "#f18a59", "critical": "#dc3c3d"}
STATUS_ICON = {"PASS": "✔", "FAIL": "✖", "SUCCEEDED": "✔", "FAILED": "✖", "SKIPPED": "↺", "REJECTED": "⊘",
               "RUNNING": "…", "PUBLISHED": "✔", "INGESTED": "…"}
INK, INK_2, GRID, AXIS, SURFACE = "#E5E7EB", "#9CA3AF", "#1F2A44", "#334155", "#111A2E"

CSS = """
<style>
:root { --dp-surface:#111A2E; --dp-border:rgba(255,255,255,0.08); --dp-ink:#E5E7EB; --dp-ink2:#9CA3AF; }
.block-container { padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1400px; }
h1, h2, h3 { letter-spacing: -0.01em; }
.dp-header { display:flex; align-items:baseline; gap:.75rem; margin-bottom:.25rem; }
.dp-header h1 { font-size:1.65rem; margin:0; }
.dp-sub { color:var(--dp-ink2); font-size:.92rem; margin-bottom:1.2rem; }
.dp-kpi { background:var(--dp-surface); border:1px solid var(--dp-border); border-radius:12px;
          padding:14px 16px 12px; height:100%; }
.dp-kpi .label { color:var(--dp-ink2); font-size:.78rem; text-transform:uppercase; letter-spacing:.06em; }
.dp-kpi .value { color:var(--dp-ink); font-size:1.55rem; font-weight:650; margin-top:2px; }
.dp-kpi .delta { font-size:.8rem; margin-top:2px; color:var(--dp-ink2); }
.dp-kpi .up { color:#53c556; } .dp-kpi .down { color:#eb6263; }
.dp-chip { display:inline-block; padding:1px 8px; border-radius:999px; font-size:.75rem;
           border:1px solid var(--dp-border); color:var(--dp-ink2); }
.dp-note { color:var(--dp-ink2); font-size:.82rem; }
div[data-testid="stDataFrame"] { border:1px solid var(--dp-border); border-radius:10px; }
</style>
"""


def _register_template() -> None:
    template = go.layout.Template()
    template.layout = go.Layout(
        font=dict(family='system-ui, -apple-system, "Segoe UI", sans-serif', color=INK, size=13),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", colorway=SERIES,
        margin=dict(l=8, r=8, t=72, b=8),
        title=dict(font=dict(size=14, color=INK), x=0, xanchor="left", y=0.98, yanchor="top"),
        xaxis=dict(gridcolor=GRID, linecolor=AXIS, zeroline=False, tickfont=dict(color=INK_2), title_font=dict(color=INK_2)),
        yaxis=dict(gridcolor=GRID, linecolor=AXIS, zeroline=False, tickfont=dict(color=INK_2), title_font=dict(color=INK_2)),
        legend=dict(orientation="h", y=1.01, yanchor="bottom", x=0, font=dict(color=INK_2)),
        hoverlabel=dict(bgcolor="#0B1220", bordercolor=AXIS, font=dict(color=INK)),
        bargap=0.25,
    )
    pio.templates["datapulse"] = template
    pio.templates.default = "datapulse"


_register_template()


def setup_page(title: str, subtitle: str) -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(f'<div class="dp-header"><h1>{html.escape(title)}</h1></div>'
                f'<div class="dp-sub">{html.escape(subtitle)}</div>', unsafe_allow_html=True)


# ------------------------------------------------------------------ formatting (INR, Indian grouping)
def _indian_group(int_part: str) -> str:
    if len(int_part) <= 3:
        return int_part
    head, tail = int_part[:-3], int_part[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def fmt_inr(value, decimals: int = 0) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "—"
    v = Decimal(str(value))
    sign = "-" if v < 0 else ""
    q = f"{abs(v):.{decimals}f}"
    int_part, _, frac = q.partition(".")
    return f"{sign}₹{_indian_group(int_part)}" + (f".{frac}" if decimals else "")


def fmt_inr_compact(value) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "—"
    v = float(value)
    if abs(v) >= 1e7:
        return f"₹{v / 1e7:,.2f} Cr"
    if abs(v) >= 1e5:
        return f"₹{v / 1e5:,.2f} L"
    return fmt_inr(v)


def fmt_int(value) -> str:
    return "—" if value is None or (isinstance(value, float) and pd.isna(value)) else _indian_group(str(int(value)))


def fmt_pct(value, decimals: int = 1) -> str:
    return "—" if value is None or (isinstance(value, float) and pd.isna(value)) else f"{float(value):.{decimals}f}%"


# ------------------------------------------------------------------ components
def kpi(label: str, value: str, delta: float | None = None, delta_label: str = "vs previous period",
        help_text: str | None = None) -> None:
    delta_html = ""
    if delta is not None and not pd.isna(delta):
        cls, arrow = ("up", "▲") if delta >= 0 else ("down", "▼")
        delta_html = f'<div class="delta"><span class="{cls}">{arrow} {abs(float(delta)):.1f}%</span> {html.escape(delta_label)}</div>'
    elif delta_label:
        delta_html = f'<div class="delta">{html.escape(delta_label)}</div>'
    title = f' title="{html.escape(help_text)}"' if help_text else ""
    st.markdown(f'<div class="dp-kpi"{title}><div class="label">{html.escape(label)}</div>'
                f'<div class="value">{html.escape(value)}</div>{delta_html}</div>', unsafe_allow_html=True)


def status_label(status: str) -> str:
    return f"{STATUS_ICON.get(status, '•')} {status}"


def empty_state(message: str, hint: str = "Run `datapulse demo` to load the synthetic dataset.") -> None:
    st.info(f"{message}\n\n{hint}", icon="ℹ️")


def figure(fig: go.Figure, height: int = 340) -> None:
    fig.update_layout(height=height)
    # keep outside value labels visible: no clipping, and headroom on horizontal bars
    fig.update_traces(cliponaxis=False, selector=dict(type="bar"))
    for tr in fig.data:
        if tr.type == "bar" and tr.orientation == "h" and tr.text is not None and len(tr.x):
            fig.update_xaxes(range=[0, max(float(v) for v in tr.x if v is not None) * 1.22])
    st.plotly_chart(fig, use_container_width=True, config={"displaylogo": False, "modeBarButtonsToRemove": ["lasso2d", "select2d"]})


def to_float(df: pd.DataFrame) -> pd.DataFrame:
    """Decimal -> float for plotting (tables keep exact values)."""
    out = df.copy()
    for c in out.columns:
        if out[c].map(lambda x: isinstance(x, Decimal)).any():
            out[c] = pd.to_numeric(out[c], errors="coerce").astype(float)
    return out


def paginate(df: pd.DataFrame, key: str, page_size_options=(10, 25, 50)) -> pd.DataFrame:
    """Client-side pagination for already size-capped result sets."""
    if df.empty:
        return df
    c1, c2, c3 = st.columns([1, 1, 3])
    size = c1.selectbox("Rows per page", page_size_options, key=f"{key}_size")
    pages = max(1, -(-len(df) // size))
    page = c2.number_input("Page", 1, pages, 1, key=f"{key}_page")
    c3.markdown(f'<div class="dp-note" style="padding-top:2rem">{len(df):,} rows · page {page} of {pages}</div>',
                unsafe_allow_html=True)
    return df.iloc[(page - 1) * size: page * size]
