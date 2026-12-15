"""Reproducible evidence for incremental loading, idempotency, rollback and SCD2 history.

Runs against a disposable database (``datapulse_evidence``) so the development warehouse is
never touched, and writes ``docs/evidence/incremental_load_evidence.{md,json}``.
Every number in the report is read back from PostgreSQL during the run.
"""

from __future__ import annotations

import csv
import json
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from etl.config import DOCS_DIR, get_settings
from etl.db import ETL_LOCK_KEY, connect
from etl.generator import generate
from etl.generator.core import content_checksum, sha256_file
from etl.migrate import create_database, migrate
from etl.orchestration.pipeline import load_batch

EVIDENCE_DB = "datapulse_evidence"

SNAPSHOT_SQL = """
SELECT
  (SELECT count(*) FROM warehouse.fact_sales)                                   AS fact_rows,
  (SELECT count(DISTINCT order_item_id) FROM warehouse.fact_sales)              AS distinct_order_items,
  (SELECT count(DISTINCT order_id) FROM warehouse.fact_sales)                   AS distinct_orders,
  (SELECT count(*) FROM warehouse.dim_customer)                                 AS customer_versions,
  (SELECT count(*) FROM warehouse.dim_customer WHERE is_current)                AS current_customers,
  (SELECT count(*) FROM warehouse.dim_product)                                  AS product_versions,
  (SELECT count(*) FROM warehouse.dim_product WHERE is_current)                 AS current_products,
  (SELECT coalesce(sum(f.net_sales_amount), 0) FROM warehouse.fact_sales f
     JOIN warehouse.dim_order_status s USING (status_code) WHERE s.is_recognized_revenue) AS recognized_revenue,
  (SELECT coalesce(sum(f.gross_profit_amount), 0) FROM warehouse.fact_sales f
     JOIN warehouse.dim_order_status s USING (status_code) WHERE s.is_recognized_revenue) AS recognized_profit,
  (SELECT count(*) FROM ops.rejected_record)                                    AS rejected_records,
  (SELECT md5(coalesce(string_agg(concat_ws(':', order_item_id, customer_key, product_key, quantity,
                                            net_sales_amount, cogs_amount, status_code), ','
                                  ORDER BY order_item_id), ''))
     FROM warehouse.fact_sales)                                                 AS fact_fingerprint
"""


def _snapshot(dbname: str) -> dict:
    with connect("admin", dbname=dbname) as conn:
        row = dict(conn.execute(SNAPSHOT_SQL).fetchone())
    return {k: (str(v) if not isinstance(v, int | str) else v) for k, v in row.items()}


def _tamper(batch_dir: Path, work: Path) -> Path:
    """Copy a batch and change one order-item quantity, re-sealing the manifest (same batch_id)."""
    target = work / f"{batch_dir.name}_tampered"
    shutil.copytree(batch_dir, target)
    items = target / "order_items.csv"
    with items.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    qty = rows[0].index("quantity")
    rows[1][qty] = str(int(rows[1][qty]) + 1)
    with items.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, lineterminator="\n").writerows(rows)
    manifest = json.loads((target / "manifest.json").read_text())
    for name in manifest["files"]:
        manifest["files"][name]["sha256"] = sha256_file(target / name)
    manifest["content_checksum"] = content_checksum({n: f["sha256"] for n, f in manifest["files"].items()})
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return target


def _scd2_examples(dbname: str) -> dict:
    with connect("admin", dbname=dbname) as conn:
        cust = conn.execute(
            """
            WITH changed AS (
                SELECT customer_id FROM warehouse.dim_customer GROUP BY customer_id HAVING count(*) > 1
                ORDER BY customer_id LIMIT 1)
            SELECT d.customer_id, d.customer_key, d.version, d.segment, d.city, d.state_code,
                   d.effective_from, d.effective_to, d.is_current,
                   (SELECT count(*) FROM warehouse.fact_sales f WHERE f.customer_key = d.customer_key) AS facts
            FROM warehouse.dim_customer d JOIN changed USING (customer_id)
            ORDER BY d.version
            """
        ).fetchall()
        prod = conn.execute(
            """
            WITH changed AS (
                SELECT product_id FROM warehouse.dim_product GROUP BY product_id HAVING count(*) > 1
                ORDER BY product_id LIMIT 1)
            SELECT d.product_id, d.product_key, d.version, d.unit_cost, d.list_price, d.effective_from,
                   d.effective_to, d.is_current,
                   (SELECT count(*) FROM warehouse.fact_sales f WHERE f.product_key = d.product_key) AS facts
            FROM warehouse.dim_product d JOIN changed USING (product_id)
            ORDER BY d.version
            """
        ).fetchall()
        integrity = conn.execute(
            """
            SELECT
              (SELECT count(*) FROM warehouse.fact_sales f JOIN warehouse.dim_customer c USING (customer_key)
                WHERE NOT (f.order_ts >= c.effective_from AND f.order_ts < c.effective_to)) AS customer_key_outside_validity,
              (SELECT count(*) FROM warehouse.fact_sales f JOIN warehouse.dim_product p USING (product_key)
                WHERE NOT (f.order_ts >= p.effective_from AND f.order_ts < p.effective_to)) AS product_key_outside_validity,
              (SELECT count(*) FROM (SELECT customer_id FROM warehouse.dim_customer WHERE is_current
                                     GROUP BY 1 HAVING count(*) > 1) x) AS customers_with_multiple_current,
              (SELECT count(*) FROM warehouse.fact_sales f JOIN warehouse.dim_product p USING (product_key)
                WHERE f.unit_cost <> p.unit_cost) AS facts_with_wrong_historical_cost
            """
        ).fetchone()
    js = lambda rows: [{k: str(v) for k, v in dict(r).items()} for r in rows]  # noqa: E731
    return {"customer": js(cust), "product": js(prod), "integrity": {k: int(v) for k, v in dict(integrity).items()}}


def run_incremental_evidence(profile: str = "small", seed: int = 42, keep_db: bool = False) -> Path:
    settings = get_settings()
    out_dir = DOCS_DIR / "evidence"
    out_dir.mkdir(parents=True, exist_ok=True)
    create_database(EVIDENCE_DB, settings, drop_existing=True)
    migrate(EVIDENCE_DB, settings)
    work = Path(tempfile.mkdtemp(prefix="datapulse_evidence_"))
    steps: list[dict] = []

    def record(step: str, expectation: str, res=None, **extra) -> dict:
        snap = _snapshot(EVIDENCE_DB)
        entry = {"step": step, "expectation": expectation, "snapshot": snap, **extra}
        if res is not None:
            entry.update(status=res.status, run_id=res.run_id, message=res.message,
                         entity_stats=[{k: v for k, v in s.items()} for s in res.entity_stats
                                       if s["entity"] in ("customers", "products", "orders", "order_items",
                                                          "dim_customer", "dim_product", "fact_sales")])
        steps.append(entry)
        return entry

    try:
        batches = generate(profile, seed, work / "src")
        b1, b2, b3 = batches

        r = load_batch(b1, dbname=EVIDENCE_DB)
        s1 = record("1. initial load (batch 1)", "SUCCEEDED; facts inserted", r)

        r = load_batch(b1, dbname=EVIDENCE_DB)
        s2 = record("2. replay identical batch 1", "SKIPPED; warehouse fingerprint unchanged", r)
        s2["unchanged_vs_previous"] = s2["snapshot"] == s1["snapshot"]

        r = load_batch(_tamper(b1, work), dbname=EVIDENCE_DB)
        s3 = record("3. batch 1 id re-sent with different content", "REJECTED; nothing written", r)
        s3["unchanged_vs_previous"] = s3["snapshot"] == s2["snapshot"]

        with connect("etl", dbname=EVIDENCE_DB, autocommit=True, settings=settings) as holder:
            holder.execute("SELECT pg_advisory_lock(%s)", (ETL_LOCK_KEY,))
            r = load_batch(b2, dbname=EVIDENCE_DB)
            holder.execute("SELECT pg_advisory_unlock(%s)", (ETL_LOCK_KEY,))
        s4 = record("4. batch 2 while another loader holds the lock", "REJECTED by advisory lock; nothing written", r)
        s4["unchanged_vs_previous"] = s4["snapshot"] == s3["snapshot"]

        r = load_batch(b2, dbname=EVIDENCE_DB, fail_after_step="load_fact_sales")
        s5 = record("5. batch 2 with injected failure after fact load", "FAILED; publish rolled back; failure logged", r)
        s5["unchanged_vs_previous"] = s5["snapshot"] == s4["snapshot"]
        with connect("admin", dbname=EVIDENCE_DB) as conn:
            s5["manifest_status_after_failure"] = conn.execute(
                "SELECT status FROM ops.batch_manifest WHERE batch_id = %s", (r.batch_id,)).fetchone()["status"]
            s5["failed_run_logged"] = conn.execute(
                "SELECT status, error_class FROM ops.etl_run WHERE run_id = %s", (r.run_id,)).fetchone()

        r = load_batch(b2, dbname=EVIDENCE_DB)
        record("6. retry batch 2", "SUCCEEDED; new + changed records applied; SCD2 versions opened", r)

        r = load_batch(b3, dbname=EVIDENCE_DB)
        s7 = record("7. batch 3 (contains injected data-quality defects)", "SUCCEEDED; defects quarantined", r)
        with connect("admin", dbname=EVIDENCE_DB) as conn:
            s7["rejections_by_category"] = {
                f"{x['source_entity']}/{x['error_category']}": x["n"] for x in conn.execute(
                    """SELECT source_entity, error_category, count(*) AS n FROM ops.rejected_record
                       WHERE batch_id = %s GROUP BY 1, 2 ORDER BY 1, 2""", (r.batch_id,))}
            s7["expected_rejections"] = json.loads((b3 / "manifest.json").read_text())["expected_rejections"]
            s7["quality"] = [{k: str(v) for k, v in dict(q).items() if k != "diagnostics"} for q in conn.execute(
                "SELECT check_id, severity, status, violation_count FROM ops.dq_result WHERE run_id = %s ORDER BY check_id",
                (r.run_id,))]

        r = load_batch(b3, dbname=EVIDENCE_DB)
        s8 = record("8. replay batch 3", "SKIPPED; unchanged", r)
        s8["unchanged_vs_previous"] = s8["snapshot"] == s7["snapshot"]

        scd2 = _scd2_examples(EVIDENCE_DB)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if not keep_db:
            with connect("admin", dbname="postgres", autocommit=True, settings=settings) as conn:
                conn.execute(f'DROP DATABASE IF EXISTS "{EVIDENCE_DB}" WITH (FORCE)')  # constant name

    payload = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "profile": profile, "seed": seed, "database": EVIDENCE_DB, "steps": steps, "scd2": scd2,
    }
    (out_dir / "incremental_load_evidence.json").write_text(json.dumps(payload, indent=2, default=str))
    (out_dir / "incremental_load_evidence.md").write_text(_render_md(payload), encoding="utf-8")
    return out_dir / "incremental_load_evidence.md"


def _render_md(p: dict) -> str:
    keys = ["fact_rows", "distinct_order_items", "distinct_orders", "customer_versions", "current_customers",
            "product_versions", "recognized_revenue", "recognized_profit", "rejected_records"]
    lines = [
        "# Incremental loading, idempotency and SCD2 — captured evidence",
        "",
        f"Generated by `datapulse evidence --profile {p['profile']} --seed {p['seed']}` at {p['generated_at']} "
        f"against the disposable database `{p['database']}`. All values below were read back from PostgreSQL "
        "during that run (raw JSON: `incremental_load_evidence.json`).",
        "",
        "## Scenario results",
        "",
        "| Step | Expected | Run status | " + " | ".join(keys) + " | fingerprint | unchanged vs previous |",
        "|---|---|---|" + "---|" * len(keys) + "---|---|",
    ]
    for s in p["steps"]:
        snap = s["snapshot"]
        lines.append(
            f"| {s['step']} | {s['expectation']} | {s.get('status', '')} | "
            + " | ".join(str(snap[k]) for k in keys)
            + f" | `{snap['fact_fingerprint'][:10]}` | {s.get('unchanged_vs_previous', '—')} |"
        )
    lines += ["", "Run messages:", ""]
    lines += [f"- **{s['step']}** → `{s.get('status')}`: {s.get('message', '')}" for s in p["steps"]]
    fail = next(s for s in p["steps"] if s["step"].startswith("5."))
    lines += [
        "",
        f"After the injected failure the manifest status is `{fail['manifest_status_after_failure']}` and the run "
        f"row (written on a separate autocommit connection) survives the rollback: `{fail['failed_run_logged']}`.",
        "",
        "## Per-entity statistics for the incremental batches",
        "",
        "| Step | Entity | received | valid | rejected | duplicates | inserted | updated | unchanged |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for s in p["steps"]:
        if s.get("status") == "SUCCEEDED":
            for e in s["entity_stats"]:
                lines.append(f"| {s['step'][:2]} | {e['entity']} | {e['received']} | {e['valid']} | {e['rejected']} | "
                             f"{e['duplicates']} | {e['inserted']} | {e['updated']} | {e['unchanged']} |")
    b3 = next(s for s in p["steps"] if s["step"].startswith("7."))
    lines += ["", "## Batch 3 quarantine: expected vs actual rejections", "",
              "| entity / category | expected (generator manifest) | actual (ops.rejected_record) |", "|---|---|---|"]
    exp = {f"{e}/{c}": n for e, cats in b3["expected_rejections"].items() for c, n in cats.items()}
    for k in sorted(set(exp) | set(b3["rejections_by_category"])):
        lines.append(f"| {k} | {exp.get(k, 0)} | {b3['rejections_by_category'].get(k, 0)} |")
    lines += ["", "Data-quality results for batch 3:", "", "| check | severity | status | violations |", "|---|---|---|---|"]
    lines += [f"| {q['check_id']} | {q['severity']} | {q['status']} | {q['violation_count']} |" for q in b3["quality"]]
    lines += ["", "## SCD Type 2 history after all batches", "", "Example customer with several versions:", ""]
    if p["scd2"]["customer"]:
        cols = list(p["scd2"]["customer"][0])
        lines += ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        lines += ["| " + " | ".join(r[c] for c in cols) + " |" for r in p["scd2"]["customer"]]
    lines += ["", "Example product with price history:", ""]
    if p["scd2"]["product"]:
        cols = list(p["scd2"]["product"][0])
        lines += ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        lines += ["| " + " | ".join(r[c] for c in cols) + " |" for r in p["scd2"]["product"]]
    lines += ["", "Historical integrity checks (all must be 0):", ""]
    lines += [f"- `{k}` = **{v}**" for k, v in p["scd2"]["integrity"].items()]
    lines.append("")
    return "\n".join(lines)
