"""Batch orchestration: extract -> ingest (txn 1) -> publish (txn 2).

Transaction boundaries
----------------------
* ops logging (etl_run, etl_step_log, batch_entity_stats, dq_result) uses a SEPARATE autocommit
  connection, so failure evidence survives the rollback of the warehouse transaction.
* txn 1 "ingest": register manifest + COPY into raw. Committed on its own so a failed publish
  can be retried without re-reading files.
* txn 2 "publish": staging -> dimensions -> facts -> data-quality gate -> materialized view
  refresh -> manifest PUBLISHED. All or nothing: a reader sees either the previous warehouse
  state or the new one, never a partial batch.
* A session-level advisory lock (pg_try_advisory_lock) guarantees a single loader.

Idempotency
-----------
batch_id + content checksum identify a batch. Same id + same checksum + PUBLISHED => replay is
SKIPPED. Same id + different checksum => REJECTED (corrections must arrive as a new batch).
INGESTED/FAILED + same checksum => controlled retry of the publish step.
"""

from __future__ import annotations

import json
import logging
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from etl.config import Settings, get_settings
from etl.db import ConcurrentLoadError, connect, loader_lock
from etl.extraction.batch import BatchValidationError, ExtractedBatch, extract_batch
from etl.ingestion.raw_loader import copy_raw, register_manifest

log = logging.getLogger(__name__)

STAGING_STEPS = [
    ("stage_regions", "SELECT * FROM staging.stage_regions(%s, %s)"),
    ("stage_channels", "SELECT * FROM staging.stage_channels(%s, %s)"),
    ("stage_categories", "SELECT * FROM staging.stage_categories(%s, %s)"),
    ("stage_suppliers", "SELECT * FROM staging.stage_suppliers(%s, %s)"),
    ("stage_customers", "SELECT * FROM staging.stage_customers(%s, %s)"),
    ("stage_products", "SELECT * FROM staging.stage_products(%s, %s)"),
    ("stage_orders", "SELECT * FROM staging.stage_orders(%s, %s)"),
    ("stage_order_items", "SELECT * FROM staging.stage_order_items(%s, %s)"),
]
WAREHOUSE_STEPS = [
    ("load_reference_dims", "SELECT * FROM warehouse.load_reference_dims(%s)"),
    ("load_dim_customer", "SELECT * FROM warehouse.load_dim_customer(%s)"),
    ("load_dim_product", "SELECT * FROM warehouse.load_dim_product(%s)"),
    ("load_fact_sales", "SELECT * FROM warehouse.load_fact_sales(%s)"),
]


class BatchConflictError(RuntimeError):
    """batch_id already used for different content."""


class BatchOrderError(RuntimeError):
    """An earlier batch of the same feed has not been published yet."""


class CriticalQualityError(RuntimeError):
    """A CRITICAL data-quality check failed; the publish transaction was rolled back."""


class InjectedFailure(RuntimeError):
    """Raised by tests/demos to prove rollback behaviour."""


@dataclass
class LoadResult:
    batch_id: str | None
    run_id: int
    status: str  # SUCCEEDED | SKIPPED | FAILED | REJECTED
    message: str = ""
    entity_stats: list[dict] = field(default_factory=list)
    quality: list[dict] = field(default_factory=list)
    duration_ms: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- ops log
class OpsLog:
    """Autocommit writer for run metadata (survives warehouse rollbacks)."""

    def __init__(self, settings: Settings, dbname: str | None) -> None:
        self.conn = connect("etl", dbname=dbname, autocommit=True, settings=settings)

    def close(self) -> None:
        self.conn.close()

    def start_run(self, run_type: str, batch_id: str | None) -> int:
        row = self.conn.execute(
            "INSERT INTO ops.etl_run (run_type, batch_id, status) VALUES (%s, %s, 'RUNNING') RETURNING run_id",
            (run_type, batch_id),
        ).fetchone()
        return int(row["run_id"])

    def set_batch(self, run_id: int, batch_id: str) -> None:
        self.conn.execute("UPDATE ops.etl_run SET batch_id = %s WHERE run_id = %s", (batch_id, run_id))

    def finish_run(self, run_id: int, status: str, *, message: str = "", error: BaseException | None = None,
                   totals: dict[str, int] | None = None) -> None:
        totals = totals or {}
        detail = None
        if error is not None:
            detail = "".join(traceback.format_exception_only(type(error), error)).strip()[:4000]
        self.conn.execute(
            """
            UPDATE ops.etl_run
               SET status = %s, finished_at = clock_timestamp(), message = %s,
                   error_class = %s, error_detail = %s,
                   rows_received = %s, rows_valid = %s, rows_rejected = %s, rows_duplicate = %s,
                   rows_inserted = %s, rows_updated = %s, rows_unchanged = %s
             WHERE run_id = %s
            """,
            (status, message[:1000] or None, type(error).__name__ if error else None, detail,
             totals.get("received"), totals.get("valid"), totals.get("rejected"), totals.get("duplicates"),
             totals.get("inserted"), totals.get("updated"), totals.get("unchanged"), run_id),
        )

    def step(self, run_id: int, name: str, status: str, started: datetime, rows: int | None, details: dict | None) -> None:
        self.conn.execute(
            """INSERT INTO ops.etl_step_log (run_id, step_name, status, started_at, finished_at, rows_affected, details)
               VALUES (%s, %s, %s, %s, clock_timestamp(), %s, %s)""",
            (run_id, name, status, started, rows, json.dumps(details, default=str) if details else None),
        )

    def entity_stats(self, run_id: int, batch_id: str, stats: dict) -> None:
        self.conn.execute(
            """INSERT INTO ops.batch_entity_stats
                   (run_id, batch_id, entity, received, valid, rejected, duplicates, inserted, updated, unchanged)
               VALUES (%(run_id)s, %(batch_id)s, %(entity)s, %(received)s, %(valid)s, %(rejected)s,
                       %(duplicates)s, %(inserted)s, %(updated)s, %(unchanged)s)""",
            {**stats, "run_id": run_id, "batch_id": batch_id},
        )

    def quality_results(self, run_id: int, batch_id: str | None, results: list[dict]) -> None:
        with self.conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO ops.dq_result (run_id, batch_id, check_id, check_name, severity, status,
                                              violation_count, diagnostics)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                [(run_id, batch_id, r["check_id"], r["check_name"], r["severity"], r["status"],
                  r["violation_count"], json.dumps(r["diagnostics"]) if r["diagnostics"] is not None else None)
                 for r in results],
            )

    def mark_manifest_failed(self, batch_id: str) -> None:
        self.conn.execute(
            "UPDATE ops.batch_manifest SET status = 'FAILED' WHERE batch_id = %s AND status <> 'PUBLISHED'",
            (batch_id,),
        )


@contextmanager
def _timed_step(ops: OpsLog, run_id: int, name: str) -> Iterator[dict]:
    started = datetime.now(UTC)
    box: dict = {"rows": None, "details": None}
    try:
        yield box
    except BaseException as exc:
        ops.step(run_id, name, "FAILED", started, box["rows"], {"error": str(exc)[:500]})
        raise
    ops.step(run_id, name, "SUCCEEDED", started, box["rows"], box["details"])


# --------------------------------------------------------------------------- helpers
def _batch_state(conn: psycopg.Connection, batch: ExtractedBatch) -> str:
    row = conn.execute(
        "SELECT status, content_checksum FROM ops.batch_manifest WHERE batch_id = %s", (batch.batch_id,)
    ).fetchone()
    if row is None:
        return "NEW"
    if row["content_checksum"] != batch.manifest.content_checksum:
        raise BatchConflictError(
            f"batch {batch.batch_id} was already received with different content "
            f"(stored checksum {row['content_checksum'][:12]}..., new {batch.manifest.content_checksum[:12]}...). "
            "Deliver corrections as a new batch_id."
        )
    return "REPLAY" if row["status"] == "PUBLISHED" else "RETRY"


def _check_sequence(conn: psycopg.Connection, batch: ExtractedBatch) -> None:
    row = conn.execute(
        """SELECT string_agg(batch_id, ', ' ORDER BY sequence_no) AS pending
             FROM ops.batch_manifest
            WHERE profile = %s AND sequence_no < %s AND status <> 'PUBLISHED'""",
        (batch.manifest.profile, batch.manifest.sequence_no),
    ).fetchone()
    if row and row["pending"]:
        raise BatchOrderError(f"earlier batches not yet published: {row['pending']}")
    gap = conn.execute(
        """SELECT %s - 1 - count(*) AS missing FROM ops.batch_manifest
            WHERE profile = %s AND sequence_no < %s""",
        (batch.manifest.sequence_no, batch.manifest.profile, batch.manifest.sequence_no),
    ).fetchone()
    if gap and gap["missing"] > 0:
        raise BatchOrderError(f"{gap['missing']} earlier batch(es) of feed '{batch.manifest.profile}' never received")


def _sum_totals(entity_stats: list[dict], malformed: int) -> dict[str, int]:
    source = [s for s in entity_stats if not s["entity"].startswith(("dim_", "fact_"))]
    fact = next((s for s in entity_stats if s["entity"] == "fact_sales"), None)
    totals = {k: sum(int(s[k]) for s in source) for k in ("received", "valid", "rejected", "duplicates")}
    totals["received"] += malformed
    totals["rejected"] += malformed
    for k in ("inserted", "updated", "unchanged"):
        totals[k] = int(fact[k]) if fact else 0
    return totals


def evaluate_quality(conn: psycopg.Connection, batch_id: str) -> list[dict]:
    rows = conn.execute("SELECT * FROM ops.evaluate_quality_checks(%s)", (batch_id,)).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------- main entry
def load_batch(
    batch_dir: Path | str,
    *,
    settings: Settings | None = None,
    dbname: str | None = None,
    fail_after_step: str | None = None,
    before_publish_commit: Callable[[psycopg.Connection], None] | None = None,
) -> LoadResult:
    """Load one batch incrementally. Never raises for expected outcomes; see LoadResult.status."""
    settings = settings or get_settings()
    t0 = time.perf_counter()
    ops = OpsLog(settings, dbname)
    run_id = ops.start_run("LOAD", None)
    batch_id: str | None = None
    entity_stats: list[dict] = []
    quality: list[dict] = []
    malformed = 0

    def result(status: str, message: str, error: BaseException | None = None) -> LoadResult:
        totals = _sum_totals(entity_stats, malformed) if entity_stats else None
        message = message.splitlines()[0] if message else message
        ops.finish_run(run_id, status, message=message, error=error, totals=totals)
        ms = int((time.perf_counter() - t0) * 1000)
        log.info("run %s batch %s -> %s (%s ms) %s", run_id, batch_id, status, ms, message)
        return LoadResult(batch_id, run_id, status, message, entity_stats, quality, ms)

    try:
        try:
            with _timed_step(ops, run_id, "extract") as box:
                batch = extract_batch(batch_dir)
                batch_id = batch.batch_id
                malformed = len(batch.malformed)
                ops.set_batch(run_id, batch_id)
                box["rows"] = sum(batch.record_counts().values())
                box["details"] = {"files": batch.record_counts(), "malformed_rows": malformed}
        except BatchValidationError as exc:
            return result("REJECTED", f"batch rejected at extraction: {exc}", exc)

        with connect("etl", dbname=dbname, settings=settings) as conn:
            try:
                lock = loader_lock(conn)
                lock.__enter__()
            except ConcurrentLoadError as exc:
                return result("REJECTED", str(exc), exc)
            try:
                try:
                    state = _batch_state(conn, batch)
                    if state == "NEW":
                        _check_sequence(conn, batch)
                except (BatchConflictError, BatchOrderError) as exc:
                    conn.rollback()
                    return result("REJECTED", str(exc), exc)
                conn.commit()
                if state == "REPLAY":
                    return result("SKIPPED", "identical batch already published; nothing to do (idempotent replay)")

                # ---------------- txn 1: ingest
                if state == "NEW":
                    with _timed_step(ops, run_id, "ingest_raw") as box:
                        register_manifest(conn, batch)
                        counts = copy_raw(conn, batch, run_id)
                        conn.commit()
                        box["rows"] = sum(counts.values())
                        box["details"] = counts
                else:
                    log.info("retrying publish of previously ingested batch %s", batch_id)

                # ---------------- txn 2: publish
                try:
                    _publish(conn, ops, run_id, batch_id, entity_stats, quality, fail_after_step)
                    if before_publish_commit:
                        before_publish_commit(conn)
                    conn.commit()
                except CriticalQualityError as exc:
                    conn.rollback()
                    ops.mark_manifest_failed(batch_id)
                    return result("FAILED", str(exc), exc)
                except Exception as exc:
                    conn.rollback()
                    ops.mark_manifest_failed(batch_id)
                    return result("FAILED", f"publish rolled back: {exc}", exc)
                return result("SUCCEEDED", f"batch {batch_id} published")
            finally:
                lock.__exit__(None, None, None)
    except Exception as exc:  # infrastructure errors (connection lost, etc.)
        if batch_id:
            with suppress(psycopg.Error):
                ops.mark_manifest_failed(batch_id)
        return result("FAILED", f"unexpected error: {exc}", exc)
    finally:
        ops.close()


def _publish(conn, ops: OpsLog, run_id: int, batch_id: str, entity_stats: list[dict], quality: list[dict],
             fail_after_step: str | None) -> None:
    for name, stmt in STAGING_STEPS + WAREHOUSE_STEPS:
        params = (batch_id, run_id) if name.startswith("stage_") else (batch_id,)
        with _timed_step(ops, run_id, name) as box:
            rows = [dict(r) for r in conn.execute(stmt, params).fetchall()]
            for r in rows:
                entity_stats.append(r)
                ops.entity_stats(run_id, batch_id, r)
            box["rows"] = sum(int(r["received"]) for r in rows)
            box["details"] = rows
        if fail_after_step == name:
            raise InjectedFailure(f"injected failure after step {name}")

    with _timed_step(ops, run_id, "quality_gate") as box:
        quality.extend(evaluate_quality(conn, batch_id))
        ops.quality_results(run_id, batch_id, quality)
        critical = [q for q in quality if q["severity"] == "CRITICAL" and q["status"] == "FAIL"]
        box["rows"] = len(quality)
        box["details"] = {"failed": [q["check_id"] for q in quality if q["status"] == "FAIL"]}
        if critical:
            names = ", ".join(f"{q['check_id']} {q['check_name']} ({q['violation_count']})" for q in critical)
            raise CriticalQualityError(f"critical data-quality checks failed: {names}")
    if fail_after_step == "quality_gate":
        raise InjectedFailure("injected failure after quality gate")

    with _timed_step(ops, run_id, "refresh_marts") as box:
        refreshed = [dict(r) for r in conn.execute("SELECT * FROM ops.refresh_marts(%s)", (run_id,)).fetchall()]
        box["rows"] = len(refreshed)
        box["details"] = refreshed

    conn.execute(
        "UPDATE ops.batch_manifest SET status = 'PUBLISHED', published_at = now(), publish_run_id = %s WHERE batch_id = %s",
        (run_id, batch_id),
    )


def run_quality(batch_id: str | None = None, *, settings: Settings | None = None, dbname: str | None = None) -> LoadResult:
    """Re-run every data-quality check against the published warehouse (read-only)."""
    settings = settings or get_settings()
    ops = OpsLog(settings, dbname)
    try:
        with connect("etl", dbname=dbname, settings=settings) as conn:
            if batch_id is None:
                row = conn.execute(
                    "SELECT batch_id FROM ops.batch_manifest WHERE status = 'PUBLISHED' ORDER BY published_at DESC LIMIT 1"
                ).fetchone()
                batch_id = row["batch_id"] if row else None
            run_id = ops.start_run("QUALITY", batch_id)
            conn.commit()
            conn.execute("SET TRANSACTION READ ONLY")
            results = evaluate_quality(conn, batch_id or "")
            conn.rollback()
        ops.quality_results(run_id, batch_id, results)
        failed = [r for r in results if r["status"] == "FAIL" and r["severity"] == "CRITICAL"]
        status = "FAILED" if failed else "SUCCEEDED"
        ops.finish_run(run_id, status, message=f"{len(results)} checks, {len(failed)} critical failures")
        return LoadResult(batch_id, run_id, status, quality=results)
    finally:
        ops.close()


def refresh_marts(*, settings: Settings | None = None, dbname: str | None = None) -> LoadResult:
    settings = settings or get_settings()
    ops = OpsLog(settings, dbname)
    try:
        run_id = ops.start_run("REFRESH", None)
        with connect("etl", dbname=dbname, settings=settings) as conn, loader_lock(conn):
            rows = [dict(r) for r in conn.execute("SELECT * FROM ops.refresh_marts(%s)", (run_id,)).fetchall()]
            conn.commit()
        ops.finish_run(run_id, "SUCCEEDED", message=f"refreshed {len(rows)} materialized views")
        return LoadResult(None, run_id, "SUCCEEDED", quality=rows)
    finally:
        ops.close()
