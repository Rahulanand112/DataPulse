"""SQL Performance Lab — saved benchmark evidence + safe, predefined query execution."""

from datetime import date, datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from components import ui
from components.guard import page_guard
from queries import data

from etl.analytics import explain_query, list_queries, run_query

ui.setup_page("SQL Performance Lab", "Benchmark numbers come from benchmarks/results/benchmark_results.json, produced "
              "by `datapulse benchmark`. Nothing on this page is estimated or typed in by hand.")

with page_guard():
    res = data.benchmark_results()
    if res is None:
        ui.empty_state("No saved benchmark results.", "Run `datapulse benchmark` to measure and save them.")
    else:
        env = res["environment"]
        st.markdown(
            f'<span class="dp-chip">PostgreSQL {env["postgres_version"]}</span> '
            f'<span class="dp-chip">{env["fact_rows"]:,} fact rows (benchmark copy)</span> '
            f'<span class="dp-chip">{res["repeats"]} timed runs per query, {res["warmup_runs"]} warm-up</span> '
            f'<span class="dp-chip">run {res["generated_at"]}</span>', unsafe_allow_html=True)
        rows = []
        for b in res["benchmarks"]:
            rows.append({"id": b["id"], "workload": b["title"], "optimization": b["optimization"],
                         "baseline median ms": b["baseline"]["median_ms"], "optimized median ms": b["optimized"]["median_ms"],
                         "speed-up ×": b["speedup"], "baseline scan": ", ".join(b["baseline"]["scan_types"]),
                         "optimized scan": ", ".join(b["optimized"]["scan_types"]), "same results": b["results_equal"]})
        summary = pd.DataFrame(rows)
        st.dataframe(summary, hide_index=True, use_container_width=True, column_config={
            "baseline median ms": st.column_config.NumberColumn(format="%.3f"),
            "optimized median ms": st.column_config.NumberColumn(format="%.3f"),
            "speed-up ×": st.column_config.NumberColumn(format="%.2f")})

        fig = go.Figure()
        for i, (key, label) in enumerate((("baseline", "Baseline"), ("optimized", "Optimized"))):
            fig.add_bar(y=[b["id"] for b in res["benchmarks"]], x=[b[key]["median_ms"] for b in res["benchmarks"]],
                        name=label, orientation="h", marker_color=ui.SERIES[i],
                        error_x=dict(type="data", symmetric=False,
                                     array=[b[key]["p90_ms"] - b[key]["median_ms"] for b in res["benchmarks"]],
                                     arrayminus=[b[key]["median_ms"] - b[key]["min_ms"] for b in res["benchmarks"]],
                                     color=ui.INK_2, thickness=1),
                        hovertemplate=f"{label}<br>%{{y}}: median %{{x:.3f}} ms<extra></extra>")
        fig.update_layout(barmode="group", title="Median execution time (whiskers: min to P90)", xaxis_title="ms (log scale)",
                          xaxis_type="log", yaxis=dict(autorange="reversed"))
        ui.figure(fig, 80 + 60 * len(res["benchmarks"]))

        pick = st.selectbox("Benchmark detail", [f'{b["id"]} — {b["title"]}' for b in res["benchmarks"]], key="bench")
        b = next(x for x in res["benchmarks"] if pick.startswith(x["id"]))
        st.markdown(f"**Workload.** {b['workload']}\n\n**Optimization.** {b['optimization']}\n\n**Why it changed (or didn't).** "
                    f"{b['explanation']}")
        left, right = st.columns(2)
        for col, key in ((left, "baseline"), (right, "optimized")):
            m = b[key]
            with col:
                st.markdown(f"**{key.title()}** — median {m['median_ms']:.3f} ms · min {m['min_ms']:.3f} · "
                            f"P90 {m['p90_ms']:.3f} · planning {m['planning_median_ms']:.3f} ms · "
                            f"shared hit {m['shared_hit']:,} / read {m['shared_read']:,} blocks")
                st.code(m["sql"], language="sql")
                with st.expander("EXPLAIN (ANALYZE, BUFFERS)", expanded=False):
                    st.code(m["plan_text"], language="text")
        if b.get("indexes"):
            st.markdown("**Indexes involved**")
            st.dataframe(pd.DataFrame(b["indexes"]), hide_index=True, use_container_width=True)
        if b.get("cold"):
            st.caption(f"Cold-cache note: {b['cold']}")
        st.markdown("**Limitations**")
        for item in res.get("limitations", []):
            st.markdown(f"- {item}")

    st.divider()
    st.subheader("Run a predefined analytical query")
    st.caption("Only queries from the reviewed SQL library can be run, as the read-only role, inside a READ ONLY "
               "transaction with a statement timeout. Parameters are typed and sent as bind parameters.")
    queries = list_queries()
    labels = {f"{q.category} · {q.title}": q for q in queries}
    q = labels[st.selectbox("Query", list(labels), key="lab_query")]
    st.markdown(f"**Objective:** {q.objective}  \n**Techniques:** {q.techniques}  \n`{q.relative_path}`")
    values = {}
    if q.params:
        cols = st.columns(len(q.params))
        for col, p in zip(cols, q.params, strict=True):
            key = f"lab_{q.name}_{p.name}"
            if p.type == "date":
                values[p.name] = col.date_input(p.name, date.fromisoformat(p.default), key=key)
            elif p.type == "int":
                values[p.name] = col.number_input(p.name, 1, 1000, int(p.default), key=key)
            elif p.type == "numeric":
                values[p.name] = col.number_input(p.name, 0.0, 1e10, float(p.default), key=key)
            elif p.type == "timestamptz":
                values[p.name] = datetime.fromisoformat(col.text_input(p.name, p.default, key=key) or p.default)
            else:
                values[p.name] = col.text_input(p.name, p.default or "", max_chars=100, key=key)
    show_plan = st.toggle("Also show EXPLAIN (ANALYZE, BUFFERS)", False, key="lab_plan")
    if st.button("Run query", type="primary", key="lab_run"):
        try:
            cols, rows = run_query(q.name, values, limit=500)
            st.dataframe(pd.DataFrame(rows, columns=cols), hide_index=True, use_container_width=True)
            st.caption(f"{len(rows)} rows (capped at 500).")
            if show_plan:
                st.code(explain_query(q.name, values), language="text")
        except ValueError as exc:
            st.error(str(exc))
    with st.expander("SQL source"):
        st.code(q.sql, language="sql")
