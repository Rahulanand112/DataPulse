"""Data Quality — check results, critical violations, rejected-record breakdown and samples."""

import plotly.graph_objects as go
import streamlit as st
from components import ui
from components.guard import page_guard
from queries import data

ui.setup_page("Data Quality", "CRITICAL checks gate publication (a failure rolls the batch back). WARNING checks "
              "report on quarantined source records and never block a load.")

with page_guard():
    dq = data.dq_latest()
    if dq.empty:
        ui.empty_state("No data-quality results yet.")
        st.stop()
    crit_fail = dq[(dq.severity == "CRITICAL") & (dq.status == "FAIL")]
    warn_fail = dq[(dq.severity == "WARNING") & (dq.status == "FAIL")]
    c = st.columns(4)
    with c[0]:
        ui.kpi("Checks", ui.fmt_int(len(dq)), None, f"latest run for batch {dq.batch_id.iloc[0]}")
    with c[1]:
        ui.kpi("Passed", ui.fmt_int((dq.status == "PASS").sum()), None, "✔")
    with c[2]:
        ui.kpi("Critical failures", ui.fmt_int(len(crit_fail)), None, "✖ blocks publication" if len(crit_fail) else "✔ none")
    with c[3]:
        ui.kpi("Warnings", ui.fmt_int(len(warn_fail)), None, "⚠ source data issues")

    if len(crit_fail):
        st.error("Critical integrity violations: " + ", ".join(crit_fail.check_id), icon="✖")
    else:
        st.success("All CRITICAL integrity checks pass for the latest run.", icon="✔")

    st.subheader("Check results")
    show = dq.copy()
    show["status"] = [f"{'✔' if s == 'PASS' else ('✖' if sev == 'CRITICAL' else '⚠')} {s}"
                      for s, sev in zip(show.status, show.severity, strict=True)]
    st.dataframe(show.drop(columns=["diagnostics"]), hide_index=True, use_container_width=True)
    failing = dq[dq.status == "FAIL"]
    if not failing.empty:
        pick = st.selectbox("Diagnostics for failing check", failing.check_id.tolist(), key="dq_diag")
        st.json(failing.set_index("check_id").loc[pick, "diagnostics"] or {}, expanded=False)

    st.subheader("Quality trend by run")
    t = data.dq_trend()
    fig = go.Figure()
    for col, label, color in (("passed", "✔ passed", ui.STATUS["good"]), ("warnings", "⚠ warnings", ui.STATUS["warning"]),
                              ("critical_failures", "✖ critical", ui.STATUS["critical"])):
        fig.add_bar(x=t.run_id.astype(str), y=t[col], name=label, marker_color=color,
                    marker_line=dict(color="#0B1220", width=1.5),
                    customdata=t[["batch_id"]], hovertemplate=f"run %{{x}} · %{{customdata[0]}}<br>{label}: %{{y}}<extra></extra>")
    fig.update_layout(barmode="stack", title="Check outcomes per run", xaxis=dict(type="category", title="run id"),
                      yaxis_title="checks")
    ui.figure(fig, 300)

    st.subheader("Rejected source records")
    rs = data.rejected_summary()
    if rs.empty:
        st.caption("No records have been rejected.")
    else:
        agg = rs.groupby(["error_category"], as_index=False).rejected_records.sum().sort_values("rejected_records")
        left, right = st.columns([2, 3])
        with left:
            fig = go.Figure(go.Bar(x=agg.rejected_records, y=agg.error_category, orientation="h",
                                   marker_color=ui.SERIES[1], text=agg.rejected_records, textposition="outside",
                                   hovertemplate="%{y}<br>%{x} records<extra></extra>"))
            fig.update_layout(title="Rejections by error category", xaxis_title="records", margin=dict(r=40))
            ui.figure(fig, 380)
        with right:
            st.dataframe(rs, hide_index=True, use_container_width=True, height=380)
        cat = st.selectbox("Sample rejected records (PII redacted)", ["All"] + sorted(rs.error_category.unique()),
                           key="rej_cat")
        samples = data.rejected_samples(None if cat == "All" else cat)
        st.dataframe(ui.paginate(samples, "rej"), hide_index=True, use_container_width=True)

    st.subheader("Source-to-warehouse reconciliation")
    rec = data.reconciliation()
    rec["status"] = ["✔ MATCH" if d == 0 else "✖ MISMATCH" for d in rec.difference]
    st.dataframe(rec, hide_index=True, use_container_width=True)
