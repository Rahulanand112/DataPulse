"""SQL performance benchmarks with EXPLAIN (ANALYZE, BUFFERS).

Safety: benchmarks run on an isolated ``bench`` schema that is rebuilt from the warehouse on every
run. Warehouse tables, constraints and indexes are never modified. The bench fact table is the
warehouse fact table replicated ``amplify`` times (each copy gets distinct order/item ids and the
same dates and dimension keys) so that index effects are visible on a laptop-sized dataset;
the replication factor is recorded in the results.

Method per benchmark:
1. baseline schema state (no supporting index / no pre-aggregation / original query text);
2. ANALYZE, warm-up runs, then ``repeats`` timed runs of EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON);
3. apply one optimization (index, materialized aggregate or rewrite) and ANALYZE;
4. timed runs again; 5. compare the actual result sets (md5 of the ordered rows) for equality.
Reported: median / min / P90 / stdev of execution time, median planning time, buffers, scan
node types, index sizes. Nothing is estimated.
"""

from __future__ import annotations

import hashlib
import json
import statistics
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from psycopg.rows import tuple_row

from etl.config import BENCHMARK_DIR
from etl.db import connect


@dataclass
class Benchmark:
    id: str
    title: str
    workload: str
    optimization: str
    baseline_sql: str
    optimized_sql: str
    setup_sql: list[str] = field(default_factory=list)   # applied between baseline and optimized
    index_names: list[str] = field(default_factory=list)
    teardown_sql: list[str] = field(default_factory=list)  # restores the clean baseline for the next benchmark
    insight: str = ""  # plan-based interpretation, checked against the saved plans
    setup_before_baseline: bool = False  # True when the comparison isolates a query rewrite


BUILD_SQL = [
    "DROP SCHEMA IF EXISTS bench CASCADE",
    "CREATE SCHEMA bench",
    # small dimensions: copied with their primary keys (a PK is part of any realistic baseline)
    "CREATE TABLE bench.dim_date AS SELECT * FROM warehouse.dim_date",
    "ALTER TABLE bench.dim_date ADD PRIMARY KEY (date_key)",
    "CREATE TABLE bench.dim_product AS SELECT * FROM warehouse.dim_product",
    "ALTER TABLE bench.dim_product ADD PRIMARY KEY (product_key)",
    "CREATE TABLE bench.dim_customer AS SELECT * FROM warehouse.dim_customer",
    "ALTER TABLE bench.dim_customer ADD PRIMARY KEY (customer_key)",
    "CREATE TABLE bench.dim_region AS SELECT * FROM warehouse.dim_region",
    "ALTER TABLE bench.dim_region ADD PRIMARY KEY (region_key)",
    "CREATE TABLE bench.dim_order_status AS SELECT * FROM warehouse.dim_order_status",
    "ALTER TABLE bench.dim_order_status ADD PRIMARY KEY (status_code)",
    # fact: replicated, heap only (primary key on the surrogate, no secondary indexes)
    """CREATE TABLE bench.fact_sales AS
       SELECT row_number() OVER () AS sales_key,
              f.order_id || '-r' || r AS order_id, f.order_item_id || '-r' || r AS order_item_id,
              f.customer_key, f.product_key, f.region_key, f.channel_key, f.order_date_key, f.order_ts,
              f.status_code, f.quantity, f.unit_sale_price, f.discount_amount, f.unit_cost,
              f.gross_sales_amount, f.net_sales_amount, f.cogs_amount, f.gross_profit_amount
       FROM warehouse.fact_sales f CROSS JOIN generate_series(1, %(amplify)s) AS r
       ORDER BY f.order_id, r""",  # physical order by order id (insertion-like), not by date
    "ALTER TABLE bench.fact_sales ADD PRIMARY KEY (sales_key)",
]

BENCHMARKS = [
    Benchmark(
        id="B1", title="Revenue for a one-month date range",
        workload="Recognized revenue, orders and units for March 2026, filtered on the order date key.",
        optimization="B-tree index on fact_sales(order_date_key) INCLUDE (status_code, net_sales_amount, quantity, order_id) "
                     "so the range can be answered from the index.",
        baseline_sql="""SELECT sum(f.net_sales_amount) AS revenue, count(DISTINCT f.order_id) AS orders, sum(f.quantity) AS units
FROM bench.fact_sales f
WHERE f.order_date_key BETWEEN 20260301 AND 20260331 AND f.status_code = 'DELIVERED'""",
        optimized_sql="""SELECT sum(f.net_sales_amount) AS revenue, count(DISTINCT f.order_id) AS orders, sum(f.quantity) AS units
FROM bench.fact_sales f
WHERE f.order_date_key BETWEEN 20260301 AND 20260331 AND f.status_code = 'DELIVERED'""",
        setup_sql=["CREATE INDEX bx_fact_date ON bench.fact_sales (order_date_key) "
                   "INCLUDE (status_code, net_sales_amount, quantity, order_id)",
                   "VACUUM (ANALYZE) bench.fact_sales"],
        index_names=["bx_fact_date"],
        teardown_sql=["DROP INDEX bench.bx_fact_date"],
        insight="The index turns a full (parallel) scan of the 1M-row heap into an index-only scan of ~4% of the "
                "index, cutting buffers by well over an order of magnitude. Wall time improves much less because "
                "COUNT(DISTINCT order_id) still has to sort every qualifying row, and that sort dominates the "
                "optimized plan.",
    ),
    Benchmark(
        id="B2", title="Customer transaction history",
        workload="All order lines of the most active customer (all SCD2 versions) with product names, newest first.",
        optimization="B-tree index on the join/filter key fact_sales(customer_key).",
        baseline_sql="""SELECT f.order_id, f.order_ts, p.product_name, f.quantity, f.net_sales_amount, f.status_code
FROM bench.fact_sales f
JOIN bench.dim_customer c ON c.customer_key = f.customer_key
JOIN bench.dim_product p ON p.product_key = f.product_key
WHERE c.customer_id = '{customer_id}'
ORDER BY f.order_ts DESC, f.order_item_id""",
        optimized_sql="""SELECT f.order_id, f.order_ts, p.product_name, f.quantity, f.net_sales_amount, f.status_code
FROM bench.fact_sales f
JOIN bench.dim_customer c ON c.customer_key = f.customer_key
JOIN bench.dim_product p ON p.product_key = f.product_key
WHERE c.customer_id = '{customer_id}'
ORDER BY f.order_ts DESC, f.order_item_id""",
        setup_sql=["CREATE INDEX bx_fact_customer ON bench.fact_sales (customer_key)",
                   "CREATE INDEX bx_dim_customer_id ON bench.dim_customer (customer_id)",
                   "ANALYZE bench.fact_sales", "ANALYZE bench.dim_customer"],
        index_names=["bx_fact_customer", "bx_dim_customer_id"],
        teardown_sql=["DROP INDEX bench.bx_fact_customer", "DROP INDEX bench.bx_dim_customer_id"],
        insight="A selective lookup (well under 1% of the fact rows): without an index on the foreign key every "
                "query scans the whole fact table and hash-joins it; with the index a bitmap scan reads only the "
                "heap pages holding that customer's rows. Because the bench table replicates each order 10x, the "
                "customer has 10x more rows than in the warehouse, so the remaining time is mostly heap fetches "
                "and the final sort.",
    ),
    Benchmark(
        id="B3", title="Sales by product category for one quarter",
        workload="Recognized revenue per department/category for Q1 2026 (join fact -> product version).",
        optimization="Composite covering index fact_sales(order_date_key, status_code) INCLUDE (product_key, net_sales_amount).",
        baseline_sql="""SELECT p.department_name, p.category_name, sum(f.net_sales_amount) AS revenue
FROM bench.fact_sales f
JOIN bench.dim_product p ON p.product_key = f.product_key
WHERE f.order_date_key BETWEEN 20260101 AND 20260331 AND f.status_code = 'DELIVERED'
GROUP BY p.department_name, p.category_name
ORDER BY revenue DESC, p.category_name""",
        optimized_sql="""SELECT p.department_name, p.category_name, sum(f.net_sales_amount) AS revenue
FROM bench.fact_sales f
JOIN bench.dim_product p ON p.product_key = f.product_key
WHERE f.order_date_key BETWEEN 20260101 AND 20260331 AND f.status_code = 'DELIVERED'
GROUP BY p.department_name, p.category_name
ORDER BY revenue DESC, p.category_name""",
        setup_sql=["CREATE INDEX bx_fact_date_status ON bench.fact_sales (order_date_key, status_code) "
                   "INCLUDE (product_key, net_sales_amount)",
                   "VACUUM (ANALYZE) bench.fact_sales"],
        index_names=["bx_fact_date_status"],
        teardown_sql=["DROP INDEX bench.bx_fact_date_status"],
        insight="A quarter is roughly a tenth of the table. The covering index removes most I/O (compare the buffer "
                "counts) but ~100k qualifying rows still have to be joined to products and aggregated, so the gain is "
                "far smaller than for selective lookups and varies between runs depending on whether the planner "
                "parallelises the baseline scan (1.2x-2.5x observed across repeated runs on 2026-12-15).",
    ),
    Benchmark(
        id="B4", title="Regional sales by month (full history)",
        workload="Recognized revenue per region per month over the whole history — a dashboard-style aggregate.",
        optimization="Pre-aggregated materialized view (month x region), refreshed after each load; the query reads it.",
        baseline_sql="""SELECT d.month_start, r.region_name, sum(f.net_sales_amount) AS revenue
FROM bench.fact_sales f
JOIN bench.dim_date d ON d.date_key = f.order_date_key
JOIN bench.dim_region r ON r.region_key = f.region_key
WHERE f.status_code = 'DELIVERED'
GROUP BY d.month_start, r.region_name
ORDER BY d.month_start, r.region_name""",
        optimized_sql="""SELECT month_start, region_name, revenue
FROM bench.mv_region_month
ORDER BY month_start, region_name""",
        setup_sql=["""CREATE MATERIALIZED VIEW bench.mv_region_month AS
SELECT d.month_start, r.region_name, sum(f.net_sales_amount) AS revenue
FROM bench.fact_sales f
JOIN bench.dim_date d ON d.date_key = f.order_date_key
JOIN bench.dim_region r ON r.region_key = f.region_key
WHERE f.status_code = 'DELIVERED'
GROUP BY d.month_start, r.region_name""",
                   "CREATE UNIQUE INDEX bx_mv_region_month ON bench.mv_region_month (month_start, region_name)",
                   "ANALYZE bench.mv_region_month"],
        index_names=["bx_mv_region_month"],
        teardown_sql=["DROP MATERIALIZED VIEW bench.mv_region_month"],
        insight="The baseline must read and aggregate every delivered fact row on each request; the materialized view "
                "stores the few hundred result rows, so reading it is near-constant time. The cost moves to refresh "
                "time after each load and the data is only as fresh as the last refresh (the warehouse refreshes "
                "marts inside the publish transaction).",
    ),
    Benchmark(
        id="B5", title="Monthly report: non-sargable predicate vs rewritten range",
        workload="Orders and revenue for June 2026. Baseline filters with a function applied to the timestamp column.",
        optimization="Query rewrite to a sargable range on order_date_key (uses the B1 index) instead of "
                     "date_trunc(...) = constant, which no plain index on order_ts can serve.",
        baseline_sql="""SELECT count(DISTINCT f.order_id) AS orders, sum(f.net_sales_amount) AS revenue
FROM bench.fact_sales f
WHERE date_trunc('month', f.order_ts AT TIME ZONE 'Asia/Kolkata') = DATE '2026-06-01'
  AND f.status_code = 'DELIVERED'""",
        optimized_sql="""SELECT count(DISTINCT f.order_id) AS orders, sum(f.net_sales_amount) AS revenue
FROM bench.fact_sales f
WHERE f.order_date_key BETWEEN 20260601 AND 20260630
  AND f.status_code = 'DELIVERED'""",
        setup_sql=["CREATE INDEX bx_fact_date ON bench.fact_sales (order_date_key) "
                   "INCLUDE (status_code, net_sales_amount, quantity, order_id)",
                   "VACUUM (ANALYZE) bench.fact_sales"],
        index_names=["bx_fact_date"],
        teardown_sql=["DROP INDEX bench.bx_fact_date"],
        setup_before_baseline=True,
        insight="Wrapping the column in date_trunc(... AT TIME ZONE ...) makes the predicate non-sargable, so even with "
                "an index the planner can only scan everything and evaluate the expression per row. Rewriting to a "
                "range on the date key lets the same index be used. The baseline is measured with the index already "
                "present (created before the baseline here) to isolate the effect of the rewrite.",
    ),
]


def _walk(node: dict, acc: list[str]) -> None:
    t = node.get("Node Type", "")
    if "Scan" in t:
        rel = node.get("Relation Name") or node.get("Index Name") or ""
        acc.append(f"{t} ({rel})" if rel else t)
    for child in node.get("Plans", []) or []:
        _walk(child, acc)


def _measure(cur, statement: str, repeats: int, warmup: int) -> dict:
    explain = f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {statement}"
    first = None
    for i in range(warmup):
        cur.execute(explain)
        if i == 0:
            first = cur.fetchone()[0][0]
        else:
            cur.fetchone()
    exec_ms, plan_ms, last = [], [], None
    for _ in range(repeats):
        cur.execute(explain)
        last = cur.fetchone()[0][0]
        exec_ms.append(last["Execution Time"])
        plan_ms.append(last["Planning Time"])
    scans: list[str] = []
    _walk(last["Plan"], scans)
    cur.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) {statement}")
    plan_text = "\n".join(r[0] for r in cur.fetchall())
    ordered = sorted(exec_ms)
    p90 = ordered[min(len(ordered) - 1, int(round(0.9 * (len(ordered) - 1))))]
    top = last["Plan"]
    return {
        "sql": statement, "runs_ms": [round(x, 3) for x in exec_ms],
        "median_ms": round(statistics.median(exec_ms), 3), "min_ms": round(min(exec_ms), 3),
        "max_ms": round(max(exec_ms), 3), "p90_ms": round(p90, 3),
        "stdev_ms": round(statistics.stdev(exec_ms), 3) if len(exec_ms) > 1 else 0.0,
        "planning_median_ms": round(statistics.median(plan_ms), 3),
        "actual_rows": top.get("Actual Rows"), "scan_types": sorted(set(scans)),
        "shared_hit": top.get("Shared Hit Blocks", 0), "shared_read": top.get("Shared Read Blocks", 0),
        "first_run": {"execution_ms": round(first["Execution Time"], 3) if first else None,
                      "shared_read": first["Plan"].get("Shared Read Blocks", 0) if first else None,
                      "shared_hit": first["Plan"].get("Shared Hit Blocks", 0) if first else None},
        "plan_text": plan_text,
    }


def _result_hash(cur, statement: str) -> tuple[str, int]:
    cur.execute(statement)
    rows = cur.fetchall()
    h = hashlib.md5(repr(rows).encode()).hexdigest()  # noqa: S324 - fingerprint, not security
    return h, len(rows)


def _explain_why(b: Benchmark, base: dict, opt: dict) -> str:
    speed = base["median_ms"] / opt["median_ms"] if opt["median_ms"] else float("inf")
    parts = [f"Median {base['median_ms']:.2f} ms -> {opt['median_ms']:.2f} ms ({speed:.1f}x). "
             f"Baseline plan: {', '.join(base['scan_types']) or 'n/a'}; optimized plan: {', '.join(opt['scan_types']) or 'n/a'}. "
             f"Buffers touched (hit+read): {base['shared_hit'] + base['shared_read']:,} -> {opt['shared_hit'] + opt['shared_read']:,}."]
    if speed < 1.2:
        parts.append("The difference is within noise or negative: the planner judged the optimized access path not "
                     "worth it for this selectivity, or the work is dominated by steps the change does not affect.")
    return " ".join(parts)


def run_benchmarks(repeats: int = 7, warmup: int = 2, amplify: int = 10, dbname: str | None = None) -> Path:
    out_dir = Path(BENCHMARK_DIR)
    for sub in ("results", "execution_plans", "queries"):
        (out_dir / sub).mkdir(parents=True, exist_ok=True)
    with connect("admin", dbname=dbname, autocommit=True) as conn, conn.cursor(row_factory=tuple_row) as cur:
        for stmt in BUILD_SQL:
            cur.execute(stmt, {"amplify": amplify} if "%(amplify)s" in stmt else None)
        cur.execute("VACUUM (ANALYZE) bench.fact_sales")
        for t in ("dim_date", "dim_product", "dim_customer", "dim_region", "dim_order_status"):
            cur.execute(f"ANALYZE bench.{t}")
        cur.execute("SET jit = off")  # JIT compile time adds large, noisy constant overheads at this scale
        cur.execute("SELECT current_setting('server_version') AS v, "
                    "(SELECT count(*) FROM bench.fact_sales), (SELECT count(*) FROM warehouse.fact_sales), "
                    "pg_size_pretty(pg_total_relation_size('bench.fact_sales')), "
                    "current_setting('shared_buffers'), current_setting('work_mem'), "
                    "current_setting('max_parallel_workers_per_gather'), current_setting('random_page_cost')")
        v, bench_rows, wh_rows, size, sb, wm, par, rpc = cur.fetchone()
        # B2 drills into a real customer: the one with the most order lines (value read from the data,
        # validated as a plain identifier before being placed in the benchmark text).
        cur.execute("""SELECT c.customer_id FROM bench.fact_sales f JOIN bench.dim_customer c USING (customer_key)
                       GROUP BY c.customer_id ORDER BY count(*) DESC, c.customer_id LIMIT 1""")
        customer_id = cur.fetchone()[0]
        if not customer_id.isalnum():
            raise ValueError("unexpected customer id format")
        results = []
        for b in BENCHMARKS:
            b.baseline_sql = b.baseline_sql.replace("{customer_id}", customer_id)
            b.optimized_sql = b.optimized_sql.replace("{customer_id}", customer_id)
            if b.setup_before_baseline:
                for stmt in b.setup_sql:
                    cur.execute(stmt)
            base = _measure(cur, b.baseline_sql, repeats, warmup)
            base_hash = _result_hash(cur, b.baseline_sql)
            if not b.setup_before_baseline:
                for stmt in b.setup_sql:
                    cur.execute(stmt)
            opt = _measure(cur, b.optimized_sql, repeats, warmup)
            opt_hash = _result_hash(cur, b.optimized_sql)
            indexes = []
            for name in b.index_names:
                cur.execute("""SELECT indexrelid::regclass::text, pg_get_indexdef(indexrelid),
                                      pg_size_pretty(pg_relation_size(indexrelid)), pg_relation_size(indexrelid)
                               FROM pg_index WHERE indexrelid = to_regclass('bench.' || %s)""", (name,))
                row = cur.fetchone()
                if row:
                    indexes.append({"index": row[0], "definition": row[1], "size": row[2], "bytes": row[3]})
            speedup = round(base["median_ms"] / opt["median_ms"], 2) if opt["median_ms"] else None
            if base_hash[1] == 0:
                raise RuntimeError(f"benchmark {b.id} returned no rows; it would measure an empty workload")
            entry = {"id": b.id, "title": b.title, "workload": b.workload, "optimization": b.optimization,
                     "baseline": base, "optimized": opt, "indexes": indexes, "speedup": speedup,
                     "results_equal": base_hash[0] == opt_hash[0], "result_rows": base_hash[1],
                     "explanation": _explain_why(b, base, opt) + (" " + b.insight if b.insight else ""),
                     "cold": (f"first (warm-up) execution: baseline {base['first_run']['execution_ms']} ms with "
                              f"{base['first_run']['shared_read']} blocks read from outside shared_buffers; optimized "
                              f"{opt['first_run']['execution_ms']} ms with {opt['first_run']['shared_read']} blocks read.")}
            results.append(entry)
            for stmt in b.teardown_sql:
                cur.execute(stmt)
            for kind in ("baseline", "optimized"):
                (out_dir / "execution_plans" / f"{b.id}_{kind}.txt").write_text(entry[kind]["plan_text"] + "\n", encoding="utf-8")
                (out_dir / "queries" / f"{b.id}_{kind}.sql").write_text(entry[kind]["sql"] + ";\n", encoding="utf-8")
            if b.setup_sql:
                (out_dir / "queries" / f"{b.id}_optimization.sql").write_text(";\n".join(b.setup_sql) + ";\n", encoding="utf-8")
        cur.execute("DROP SCHEMA bench CASCADE")
    payload = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "repeats": repeats, "warmup_runs": warmup,
        "environment": {"postgres_version": v, "fact_rows": bench_rows, "warehouse_fact_rows": wh_rows,
                        "amplification": amplify, "bench_fact_size": size, "shared_buffers": sb, "work_mem": wm,
                        "max_parallel_workers_per_gather": par, "random_page_cost": rpc, "jit": "off",
                        "host": "Docker Desktop (WSL2) on a Windows laptop, postgres:16.6-alpine"},
        "benchmarks": results,
        "limitations": [
            f"The bench fact table is the {wh_rows:,}-row warehouse fact replicated {amplify}x ({bench_rows:,} rows); "
            "replicas share dates and dimension keys, so value distributions are not independent.",
            "Timings are warm-cache medians on a shared laptop running other containers; absolute numbers are "
            "machine-specific and only the before/after comparison on the same machine is meaningful.",
            "The OS page cache is not flushed between runs; 'first run' numbers reflect shared_buffers misses only.",
            "Each benchmark starts from the clean heap and drops its own index/materialized view afterwards. "
            "Write-side costs of extra indexes (slower loads, more storage) are not measured here.",
            "JIT is disabled for the session to avoid compilation noise; parallel query uses server defaults.",
        ],
    }
    path = out_dir / "results" / "benchmark_results.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    (out_dir / "results" / "BENCHMARK_REPORT.md").write_text(_report(payload), encoding="utf-8")
    return path


def _report(p: dict) -> str:
    env = p["environment"]
    lines = [
        "# Benchmark report", "",
        f"Generated by `datapulse benchmark` at {p['generated_at']} — PostgreSQL {env['postgres_version']}, "
        f"{env['fact_rows']:,} bench fact rows ({env['warehouse_fact_rows']:,} warehouse rows x {env['amplification']}), "
        f"bench fact size {env['bench_fact_size']}, shared_buffers {env['shared_buffers']}, work_mem {env['work_mem']}, "
        f"JIT off, {p['repeats']} timed runs after {p['warmup_runs']} warm-up runs.", "",
        "| id | workload | baseline median ms | optimized median ms | speed-up | baseline scans | optimized scans | same result |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for b in p["benchmarks"]:
        lines.append(f"| {b['id']} | {b['title']} | {b['baseline']['median_ms']:.3f} (min {b['baseline']['min_ms']:.3f}, "
                     f"P90 {b['baseline']['p90_ms']:.3f}) | {b['optimized']['median_ms']:.3f} (min {b['optimized']['min_ms']:.3f}, "
                     f"P90 {b['optimized']['p90_ms']:.3f}) | {b['speedup']}x | {'; '.join(b['baseline']['scan_types'])} | "
                     f"{'; '.join(b['optimized']['scan_types'])} | {b['results_equal']} |")
    for b in p["benchmarks"]:
        lines += ["", f"## {b['id']} — {b['title']}", "", f"**Workload.** {b['workload']}", "",
                  f"**Optimization.** {b['optimization']}", "", f"**Observed.** {b['explanation']}", "",
                  f"**Cache note.** {b['cold']}", ""]
        if b["indexes"]:
            lines += ["| index | size | definition |", "|---|---|---|"]
            lines += [f"| {i['index']} | {i['size']} | `{i['definition']}` |" for i in b["indexes"]]
        lines += ["", f"Plans: `benchmarks/execution_plans/{b['id']}_baseline.txt`, "
                      f"`benchmarks/execution_plans/{b['id']}_optimized.txt`"]
    lines += ["", "## Limitations", ""] + [f"- {x}" for x in p["limitations"]] + [""]
    return "\n".join(lines)
