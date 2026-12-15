"""ETL Operations — batches, runs, durations, entity statistics, freshness."""

import plotly.graph_objects as go
import streamlit as st
from components import ui
from components.guard import page_guard
from queries import data

ui.setup_page("ETL Operations", "Every load is recorded in ops.etl_run on a separate autocommit connection, so "
              "failed runs stay visible after their warehouse transaction rolls back.")

STATUS_COLOR = {"SUCCEEDED": ui.STATUS["good"], "SKIPPED": ui.SERIES[0], "FAILED": ui.STATUS["critical"],
                "REJECTED": ui.STATUS["serious"], "RUNNING": ui.STATUS["warning"]}

with page_guard():
    health = data.pipeline_health()
    runs = data.etl_runs()
    if runs.empty:
        ui.empty_state("No ETL runs recorded yet.")
        st.stop()
    h = health.iloc[0]
    fr = data.freshness().iloc[0]
    c = st.columns(5)
    with c[0]:
        ui.kpi("Load runs", ui.fmt_int(h.load_runs), None, f"{ui.fmt_int(h.succeeded)} succeeded")
    with c[1]:
        ui.kpi("Success rate", ui.fmt_pct(h.success_rate_pct), None, "succeeded + idempotent skips")
    with c[2]:
        ui.kpi("Failed / rejected", f"{ui.fmt_int(h.failed)} / {ui.fmt_int(h.rejected_batches)}", None,
               "rolled back or refused")
    with c[3]:
        ui.kpi("Avg load duration", f"{float(h.avg_load_ms or 0) / 1000:.2f} s", None, "successful loads")
    with c[4]:
        ui.kpi("Last published batch", str(fr.last_published_batch or "—"), None,
               f"source extracted {fr.source_extracted_at:%d %b %Y}" if fr.source_extracted_at is not None else "")

    st.subheader("Batch manifest")
    b = data.batches()
    b["status"] = b["status"].map(ui.status_label)
    st.dataframe(b.drop(columns=["content_checksum"]), hide_index=True, use_container_width=True)
    st.caption("A batch id is bound to the SHA-256 checksum of its files. Re-sending identical content is skipped; "
               "re-using the id for different content is rejected.")

    st.subheader("Recent pipeline runs")
    r = runs.copy()
    fig = go.Figure()
    for status, color in STATUS_COLOR.items():
        sub = r[r.status == status]
        if not sub.empty:
            fig.add_bar(x=sub.run_id.astype(str), y=sub.duration_ms / 1000, name=f"{ui.STATUS_ICON.get(status, '')} {status}",
                        marker_color=color, customdata=sub[["batch_id", "run_type"]],
                        hovertemplate="run %{x} · %{customdata[1]}<br>%{customdata[0]}<br>%{y:.2f} s<extra></extra>")
    fig.update_layout(title="Run duration by run (seconds)", xaxis=dict(type="category", title="run id"),
                      yaxis_title="seconds", barmode="overlay")
    ui.figure(fig, 300)
    show = r[["run_id", "run_type", "batch_id", "status", "started_at", "finished_at", "duration_ms", "rows_received",
              "rows_valid", "rows_rejected", "rows_duplicate", "rows_inserted", "rows_updated", "rows_unchanged",
              "message", "error_class"]].copy()
    show["status"] = show["status"].map(ui.status_label)
    st.dataframe(ui.paginate(show, "runs"), hide_index=True, use_container_width=True)
    st.caption("rows_inserted / rows_updated / rows_unchanged refer to fact_sales rows; received/valid/rejected are "
               "source records across all entities.")

    st.subheader("Run detail")
    run_id = st.selectbox("Run", r.run_id.tolist(), key="ops_run",
                          format_func=lambda x: f"#{x} · {r.set_index('run_id').loc[x, 'batch_id']} · "
                                                f"{r.set_index('run_id').loc[x, 'status']}")
    left, right = st.columns([3, 2])
    with left:
        st.markdown("**Per-entity statistics**")
        es = data.entity_stats(run_id)
        if es.empty:
            st.caption("No entity statistics (run skipped or rejected before staging).")
        else:
            st.dataframe(es, hide_index=True, use_container_width=True)
    with right:
        st.markdown("**Steps**")
        steps = data.run_steps(run_id)
        steps["status"] = steps["status"].map(ui.status_label)
        st.dataframe(steps, hide_index=True, use_container_width=True)

    st.subheader("Data freshness")
    mv = data.mview_freshness()
    st.dataframe(mv, hide_index=True, use_container_width=True)
    st.caption("Materialized views are refreshed (CONCURRENTLY) inside the publish transaction of each successful "
               "batch, so they are as fresh as the latest published batch — they are not real-time.")
