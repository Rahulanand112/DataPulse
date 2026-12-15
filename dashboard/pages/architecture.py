"""Architecture — pipeline, warehouse schema, lineage, SQL techniques and documentation map."""

import pandas as pd
import streamlit as st
from components import ui
from components.guard import page_guard
from queries import data

from etl.analytics import list_queries

ui.setup_page("Architecture", "How data moves from CSV batches to these dashboards, and where each guarantee is enforced.")

FLOW = """
digraph G {
  rankdir=TB; bgcolor="transparent"; nodesep=0.5; ranksep=0.35; node [shape=box style="rounded,filled" fillcolor="#111A2E" color="#334155"
  fontcolor="#E5E7EB" fontname="Helvetica" fontsize=12]; edge [color="#64748B" fontcolor="#9CA3AF" fontsize=9 fontname="Helvetica"];
  csv [label="CSV batches\\n+ manifest.json\\n(sha256)"];
  ext [label="Python extract\\nPydantic manifest,\\nheader & checksum checks"];
  raw [label="raw schema\\ntext landing,\\nlineage columns"];
  stg [label="staging schema\\ntyped latest state,\\nvalidation rules"];
  rej [label="ops.rejected_record\\nquarantine", fillcolor="#2A1A1A"];
  wh [label="warehouse schema\\nstar schema\\nSCD1 / SCD2"];
  dq [label="DQ gate\\n18 CRITICAL + 5 WARNING", fillcolor="#1A2A1F"];
  marts [label="marts schema\\nviews, materialized views,\\nmetric functions"];
  dash [label="Streamlit dashboard\\nread-only role"];
  ops [label="ops schema\\nruns, steps, manifests,\\nDQ results (autocommit)"];
  {rank=same; ext; ops;}
  {rank=same; stg; rej;}
  csv -> ext;
  ext -> raw [label="COPY (txn 1)"];
  raw -> stg [label="SQL functions (txn 2)"];
  stg -> rej [label="invalid"];
  stg -> wh [label="dims then facts"];
  wh -> dq;
  dq -> marts [label="REFRESH CONCURRENTLY"];
  marts -> dash;
  ext -> ops [style=dashed]; dq -> ops [style=dashed];
}
"""

STAR = """
digraph S {
  bgcolor="transparent"; layout=neato; overlap=false; node [shape=plaintext fontcolor="#E5E7EB" fontname="Helvetica" fontsize=10];
  edge [color="#64748B"];
  f [label=<<table border="1" cellborder="0" color="#10B981" bgcolor="#0F2A22" cellpadding="3"><tr><td><b>fact_sales</b></td></tr>
     <tr><td align="left">grain: 1 row / order item</td></tr><tr><td align="left">customer_key, product_key</td></tr>
     <tr><td align="left">region_key, channel_key</td></tr><tr><td align="left">order_date_key, status_code</td></tr>
     <tr><td align="left">quantity, unit_sale_price, discount</td></tr><tr><td align="left">net_sales, cogs, gross_profit</td></tr>
     <tr><td align="left">allocated_shipping, batch_id</td></tr></table>> pos="0,0!"];
  c [label=<<table border="1" cellborder="0" color="#338ced" bgcolor="#111A2E" cellpadding="3"><tr><td><b>dim_customer</b> (SCD2)</td></tr>
     <tr><td align="left">segment, city, state</td></tr><tr><td align="left">effective_from / to, is_current</td></tr></table>> pos="-3.2,1.6!"];
  p [label=<<table border="1" cellborder="0" color="#338ced" bgcolor="#111A2E" cellpadding="3"><tr><td><b>dim_product</b> (SCD2)</td></tr>
     <tr><td align="left">category, supplier</td></tr><tr><td align="left">unit_cost, list_price, validity</td></tr></table>> pos="3.2,1.6!"];
  d [label=<<table border="1" cellborder="0" color="#338ced" bgcolor="#111A2E" cellpadding="3"><tr><td><b>dim_date</b></td></tr>
     <tr><td align="left">day, week, month, quarter,</td></tr><tr><td align="left">year, fiscal year, weekend</td></tr></table>> pos="-3.2,-1.6!"];
  r [label=<<table border="1" cellborder="0" color="#338ced" bgcolor="#111A2E" cellpadding="3"><tr><td><b>dim_region</b> (SCD1)</td></tr>
     <tr><td align="left">state, region, country</td></tr></table>> pos="3.2,-1.6!"];
  ch [label=<<table border="1" cellborder="0" color="#338ced" bgcolor="#111A2E" cellpadding="3"><tr><td><b>dim_channel</b> (SCD1)</td></tr>
     <tr><td align="left">channel, category</td></tr></table>> pos="0,-2.4!"];
  s [label=<<table border="1" cellborder="0" color="#338ced" bgcolor="#111A2E" cellpadding="3"><tr><td><b>dim_order_status</b></td></tr>
     <tr><td align="left">is_recognized_revenue</td></tr></table>> pos="0,2.4!"];
  c -> f; p -> f; d -> f; r -> f; ch -> f; s -> f;
}
"""

with page_guard():
    st.subheader("Pipeline and data lineage")
    st.graphviz_chart(FLOW, use_container_width=True)
    st.markdown("""
| Layer | Schema | Responsibility | Written by | Read by |
|---|---|---|---|---|
| Landing | `raw` | Source rows as text + file, row number, batch id | ETL (COPY) | staging functions |
| Validation | `staging` | Typed, cleaned latest valid version per business key; rejects to `ops` | `staging.stage_*()` | dimension/fact loaders |
| Warehouse | `warehouse` | Star schema, SCD1/SCD2 dimensions, order-item fact | `warehouse.load_*()` | marts |
| Presentation | `marts` | Business views, materialized views, metric functions | migrations | dashboard (read-only) |
| Operations | `ops` | Manifests, runs, steps, entity stats, rejects, DQ results | ETL (autocommit) | ops marts views |
""")
    st.subheader("Star schema")
    st.graphviz_chart(STAR, use_container_width=True)
    st.caption("Facts reference the dimension version valid at order time (point-in-time lookup on the half-open "
               "interval [effective_from, effective_to)). Shipping fees are allocated to lines proportionally and kept "
               "out of revenue.")

    st.subheader("Current warehouse size")
    left, right = st.columns(2)
    with left:
        st.dataframe(data.row_counts(), hide_index=True, use_container_width=True)
    with right:
        st.dataframe(data.storage()[["schema_name", "object_name", "object_type", "approx_rows", "total_size"]],
                     hide_index=True, use_container_width=True, height=420)

    st.subheader("SQL query library")
    lib = pd.DataFrame([{"query": q.name, "category": q.category, "title": q.title, "techniques": q.techniques,
                         "file": q.relative_path} for q in list_queries()])
    st.dataframe(lib, hide_index=True, use_container_width=True)

    st.subheader("Documentation")
    st.markdown("""
- `README.md` — overview, setup, results
- `docs/ARCHITECTURE.md` — layers, decisions (OLTP vs OLAP, SQL-first, transactions)
- `docs/DATABASE_SCHEMA.md`, `docs/DATA_DICTIONARY.md` — tables, columns, constraints, grain
- `docs/ETL_PIPELINE.md` — batches, idempotency, SCD policy, concurrency
- `docs/SQL_QUERY_CATALOG.md` — every library query with objective and techniques
- `docs/DATA_QUALITY.md`, `docs/PERFORMANCE_BENCHMARKS.md`, `docs/SECURITY.md`
- `docs/DEMO_GUIDE.md`, `docs/INTERVIEW_GUIDE.md`, `docs/evidence/` — captured run evidence
""")
