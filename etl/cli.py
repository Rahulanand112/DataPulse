"""DataPulse command-line interface.

    datapulse db init                         create roles + apply migrations
    datapulse db reset --yes-destroy-dev-data drop & rebuild all DataPulse schemas (dev DB only)
    datapulse generate --profile standard     write 3 synthetic CSV batches
    datapulse load <batch_dir>                incremental load of one batch
    datapulse load-all --profile standard     load every generated batch in sequence
    datapulse quality [--batch-id ID]         re-run data-quality checks
    datapulse refresh                         refresh materialized views
    datapulse status                          warehouse row counts, batches, recent runs
    datapulse analytics list|run NAME         SQL query library
    datapulse benchmark                       EXPLAIN ANALYZE benchmarks -> benchmarks/results
    datapulse evidence                        incremental/idempotency scenario -> docs/evidence
    datapulse demo                            init + generate + load-all (+ replay) in one go
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from etl.config import get_settings

log = logging.getLogger("datapulse")


def _batches(profile: str, data_dir: Path) -> list[Path]:
    root = data_dir / profile
    found = sorted(p for p in root.glob("batch_*") if (p / "manifest.json").is_file())
    if not found:
        raise SystemExit(f"no generated batches under {root}; run `datapulse generate --profile {profile}` first")
    return found


def _print_result(res) -> None:
    print(f"[{res.status}] run={res.run_id} batch={res.batch_id} {res.duration_ms} ms - {res.message}")
    for s in res.entity_stats:
        print(f"    {s['entity']:<14} received={s['received']:>7} valid={s['valid']:>7} rejected={s['rejected']:>5} "
              f"dup={s['duplicates']:>4} ins={s['inserted']:>7} upd={s['updated']:>5} unch={s['unchanged']:>6}")
    failed = [q for q in res.quality if q.get("status") == "FAIL"]
    if res.quality:
        print(f"    quality: {len(res.quality) - len(failed)} passed, {len(failed)} failed "
              + ", ".join(f"{q['check_id']}({q['severity'][0]}:{q['violation_count']})" for q in failed))


def cmd_db(args) -> int:
    from etl.migrate import migrate, reset

    if args.action == "init":
        applied = migrate(args.db)
        print(f"migrations applied: {len(applied['versioned'])} versioned, {len(applied['repeatable'])} repeatable")
    elif args.action == "reset":
        reset(args.db, confirm=args.yes_destroy_dev_data)
        print("all DataPulse schemas dropped and rebuilt")
    return 0


def cmd_generate(args) -> int:
    from etl.generator import generate

    settings = get_settings()
    out = Path(args.out) if args.out else settings.data_dir
    for p in generate(args.profile, args.seed if args.seed is not None else settings.seed, out):
        m = json.loads((p / "manifest.json").read_text())
        rows = {k.removesuffix(".csv"): v["rows"] for k, v in m["files"].items()}
        print(f"{m['batch_id']}: {p}  orders={rows['orders']} order_items={rows['order_items']} "
              f"customers={rows['customers']} products={rows['products']}")
    return 0


def cmd_load(args) -> int:
    from etl.orchestration.pipeline import load_batch

    res = load_batch(args.batch_dir, dbname=args.db)
    _print_result(res)
    return 0 if res.status in ("SUCCEEDED", "SKIPPED") else 1


def cmd_load_all(args) -> int:
    from etl.migrate import reset
    from etl.orchestration.pipeline import load_batch

    settings = get_settings()
    if args.full_refresh:
        reset(args.db, confirm=args.yes_destroy_dev_data)
        print("full refresh: schemas rebuilt")
    code = 0
    for b in _batches(args.profile, Path(args.data_dir) if args.data_dir else settings.data_dir):
        res = load_batch(b, dbname=args.db)
        _print_result(res)
        if res.status not in ("SUCCEEDED", "SKIPPED"):
            code = 1
            break
    return code


def cmd_quality(args) -> int:
    from etl.orchestration.pipeline import run_quality

    res = run_quality(args.batch_id, dbname=args.db)
    _print_result(res)
    for q in res.quality:
        print(f"    {q['check_id']} {q['severity']:<8} {q['status']:<4} {q['violation_count']:>6}  {q['check_name']}")
    return 0 if res.status == "SUCCEEDED" else 1


def cmd_refresh(args) -> int:
    from etl.orchestration.pipeline import refresh_marts

    res = refresh_marts(dbname=args.db)
    for r in res.quality:
        print(f"refreshed {r['mview_name']}: {r['row_count']} rows in {r['duration_ms']} ms")
    return 0


def cmd_status(args) -> int:
    from etl.db import connect

    with connect("admin", dbname=args.db) as conn:
        print("row counts:")
        for r in conn.execute("SELECT * FROM marts.v_warehouse_row_counts"):
            print(f"    {r['schema_name']}.{r['table_name']:<18} {r['row_count']:>10}")
        print("batches:")
        for r in conn.execute("SELECT batch_id, status, published_at, load_attempts FROM marts.v_batches ORDER BY batch_id"):
            print(f"    {r['batch_id']:<16} {r['status']:<10} attempts={r['load_attempts']} published={r['published_at']}")
        print("recent runs:")
        for r in conn.execute("SELECT * FROM marts.v_etl_runs ORDER BY run_id DESC LIMIT 8"):
            print(f"    #{r['run_id']:<4} {r['run_type']:<8} {r['batch_id'] or '-':<16} {r['status']:<9} "
                  f"{r['duration_ms'] or 0:>7} ms  {r['message'] or ''}")
        k = conn.execute("SELECT * FROM marts.fn_kpi_summary('2000-01-01', '2100-01-01')").fetchone()
        print(f"lifetime: recognized revenue INR {k['recognized_revenue']:,} | completed orders {k['completed_orders']:,} "
              f"| gross margin {k['gross_margin_pct']}% | AOV INR {k['avg_order_value']}")
    return 0


def cmd_analytics(args) -> int:
    from etl.analytics import list_queries, run_query

    if args.action == "list":
        for q in list_queries():
            print(f"{q.name:<48} {q.category:<12} {q.title}")
        return 0
    params = dict(p.split("=", 1) for p in (args.param or []))
    cols, rows = run_query(args.name, params, dbname=args.db, limit=args.limit)
    print(" | ".join(cols))
    for r in rows:
        print(" | ".join("" if v is None else str(v) for v in r))
    return 0


def cmd_benchmark(args) -> int:
    from etl.benchmark.runner import run_benchmarks

    out = run_benchmarks(repeats=args.repeats, dbname=args.db)
    print(f"benchmark results written to {out}")
    return 0


def cmd_evidence(args) -> int:
    from etl.evidence import run_incremental_evidence

    out = run_incremental_evidence(profile=args.profile, seed=args.seed)
    print(f"evidence written to {out}")
    return 0


def cmd_demo(args) -> int:
    from etl.generator import generate
    from etl.migrate import migrate
    from etl.orchestration.pipeline import load_batch

    settings = get_settings()
    migrate(args.db)
    print("1/4 schema ready")
    paths = generate(args.profile, settings.seed, settings.data_dir)
    print(f"2/4 generated {len(paths)} batches ({args.profile})")
    for p in paths:
        res = load_batch(p, dbname=args.db)
        _print_result(res)
        if res.status not in ("SUCCEEDED", "SKIPPED"):
            return 1
    print("3/4 all batches loaded")
    res = load_batch(paths[0], dbname=args.db)
    print(f"4/4 replay of {res.batch_id}: {res.status} ({res.message})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="datapulse", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", help="override target database name (default from DATAPULSE_DB_NAME)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("db", help="database initialisation")
    s.add_argument("action", choices=["init", "reset"])
    s.add_argument("--yes-destroy-dev-data", action="store_true", help="required for reset")
    s.set_defaults(func=cmd_db)

    s = sub.add_parser("generate", help="generate synthetic batches")
    s.add_argument("--profile", choices=["small", "standard", "large"], default="standard")
    s.add_argument("--seed", type=int)
    s.add_argument("--out")
    s.set_defaults(func=cmd_generate)

    s = sub.add_parser("load", help="incrementally load one batch directory")
    s.add_argument("batch_dir")
    s.set_defaults(func=cmd_load)

    s = sub.add_parser("load-all", help="load every generated batch of a profile in order")
    s.add_argument("--profile", choices=["small", "standard", "large"], default="standard")
    s.add_argument("--data-dir")
    s.add_argument("--full-refresh", action="store_true", help="drop and rebuild schemas first (dev DB only)")
    s.add_argument("--yes-destroy-dev-data", action="store_true")
    s.set_defaults(func=cmd_load_all)

    s = sub.add_parser("quality", help="re-run data-quality checks")
    s.add_argument("--batch-id")
    s.set_defaults(func=cmd_quality)

    s = sub.add_parser("refresh", help="refresh materialized views")
    s.set_defaults(func=cmd_refresh)

    s = sub.add_parser("status", help="show warehouse status")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("analytics", help="SQL query library")
    s.add_argument("action", choices=["list", "run"])
    s.add_argument("name", nargs="?")
    s.add_argument("--param", action="append", help="key=value (repeatable)")
    s.add_argument("--limit", type=int, default=50)
    s.set_defaults(func=cmd_analytics)

    s = sub.add_parser("benchmark", help="run SQL performance benchmarks")
    s.add_argument("--repeats", type=int, default=7)
    s.set_defaults(func=cmd_benchmark)

    s = sub.add_parser("evidence", help="run the incremental-loading evidence scenario")
    s.add_argument("--profile", choices=["small", "standard"], default="small")
    s.add_argument("--seed", type=int, default=42)
    s.set_defaults(func=cmd_evidence)

    s = sub.add_parser("demo", help="one-command demo initialisation")
    s.add_argument("--profile", choices=["small", "standard"], default="standard")
    s.set_defaults(func=cmd_demo)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("psycopg").setLevel(logging.WARNING)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
