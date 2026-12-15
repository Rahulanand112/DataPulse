# CLAUDE.md — DataPulse project conventions

DataPulse is a SQL-first PostgreSQL 16 data warehouse + ETL + Streamlit BI demo built on
synthetic Indian e-commerce data (INR). Read `TASKS.md` for current status before working.

## Environment
- Project root: this folder. Python venv: `.venv` (Python 3.11 locally; Docker/CI use 3.12).
  Run tools as `.venv/Scripts/python -m ...` (Windows) — `datapulse` console script after `pip install -e .`.
- PostgreSQL runs in Docker: `docker compose up -d db` → `127.0.0.1:55432` (never 0.0.0.0).
- Config only via env vars / gitignored `.env` (template `.env.example`). Never print passwords or DSNs.
- Host disk C: is tight (~12 GB free on 2026-12-15 after the user freed space; it hit 0 once and froze
  PostgreSQL). Do not run the `large` profile locally; do not prune the user's Docker data without asking.
- Port 8501 belongs to another project's container on this machine: run the dashboard locally on 8502
  (`DATAPULSE_DASHBOARD_PORT=8502` in `.env`; launch config "dashboard" in ../.claude/launch.json).

## Architecture (layers = schemas)
raw (text landing) → staging (typed, validated latest state) → warehouse (star schema, SCD1/2)
→ marts (views, materialized views, metric functions) → dashboard. `ops` = run logs, manifests,
rejects, DQ results. Dashboard role reads **marts only**.

## SQL conventions
- Versioned DDL: `sql/migrations/V###__name.sql` (never edit once applied — add a new file).
- Repeatable logic: `sql/{transformations,dimensions,facts,quality,marts}/R__NN_name.sql`; applied in
  filename order, all re-applied when any changes. Marts script drops & recreates all marts views.
- Business timezone Asia/Kolkata; SCD2 half-open `[effective_from, effective_to)`, open end 9999-12-31.
- Money NUMERIC(12,2)/(14,2). Revenue = net_sales of DELIVERED lines (dim_order_status policy), excl. shipping.
- Validation rule output: `problem = 'CATEGORY|reason'`; first failing rule wins.
- `marts.fn_*` date parameters are INCLUSIVE (`p_start <= order_date <= p_end`).
- Group roles `dp_etl_writer`, `dp_analytics_reader`; login users from env are members.

## Commands
- `datapulse db init | db reset --yes-destroy-dev-data | generate | load | load-all | quality | refresh | status`
  `| analytics list/run | benchmark | evidence | demo`
- Regenerate reference docs after schema/library changes: `.venv/Scripts/python scripts/generate_docs.py`
- Test DBs: `datapulse_test` (generated small), `_fx` (hand fixture), `_px` (failure scenarios); all disposable.
- Tests: `.venv/Scripts/python -m pytest` (integration tests create/drop `datapulse_test`).
- Lint: `.venv/Scripts/python -m ruff check .`

## Rules
- Never fabricate benchmark numbers or test results; regenerate from commands.
- Numbers in README/docs come from recorded runs (2026-12-15); re-run and update together if data changes.
- Destructive resets only on databases named `datapulse*`, and only with the explicit flag.
