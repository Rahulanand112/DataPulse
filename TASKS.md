# TASKS.md — implementation tracker

Status legend: [x] done & verified · [~] in progress · [ ] not started · [-] deliberately not done

## Phase 1 — Foundation
- [x] Workspace inspection (Python 3.11 + 3.14 via `py`, Docker 29.6, no local psql)
- [x] venv + dependencies, pyproject, .env.example, .gitignore, Dockerfile, docker-compose.yml
- [x] PostgreSQL 16.6 container healthy on 127.0.0.1:55432
- [x] App image `datapulse-app:1.0.0` built; compose `etl` (demo → all SKIPPED) and `dashboard` (healthy, 127.0.0.1 only) verified 2026-12-15
- [x] CLAUDE.md / TASKS.md

## Phase 2 — Database & dataset
- [x] Migrations V001–V007 (schemas, roles, ops, raw, staging, warehouse star, indexes, catalogue comments)
- [x] Repeatable SQL: staging validators, SCD loaders, fact loader, 23 DQ checks, marts (32 views, 3 mviews, 3 functions)
- [x] Synthetic generator: small / standard (101,784 items) / large (not run), 3 batches, declared defects

## Phase 3 — Core ETL
- [x] CSV extraction + Pydantic manifest + sha256 + header checks, malformed-row capture
- [x] Raw ingestion via COPY with lineage
- [x] Publish transaction + autocommit run/step/entity logging

## Phase 4 — Advanced behaviour
- [x] Incremental batches, replay SKIPPED, changed-content REJECTED, advisory lock, ordering guard, retry
- [x] SCD1/SCD2 with point-in-time re-keying; late-arriving changes quarantined
- [x] DQ gate (CRITICAL blocks publish) with results persisted outside the rollback
- [x] Evidence: `datapulse evidence` → docs/evidence/

## Phase 5 — Analytics
- [x] SQL library: 28 queries in sql/analytics + typed runner (`datapulse analytics`)
- [x] Marts views / mviews / metric functions, reconciliation view

## Phase 6 — Dashboard
- [x] 8 Streamlit pages on marts with reader role (verified in browser 2026-12-15, no exceptions)

## Phase 7 — Testing & optimisation
- [x] pytest: 97 tests (21 unit, 76 integration) — all passing
- [x] Benchmarks B1–B5 with real EXPLAIN ANALYZE BUFFERS (1,016,650-row bench copy)
- [x] GitHub Actions workflow — run #1 on GitHub passed 2026-12-15 (lint, migrations x2, 97 tests, smoke load, Docker build)

## Phase 8 — Documentation
- [x] README, docs/* (generated dictionary, query catalogue, DQ checks), LICENSE, data/samples

## Deliberately not done / optional
- [-] `large` profile run (disk space on the dev machine)
- [-] Partitioning, dbt, Airflow (documented as future work in docs/ARCHITECTURE.md)

## Decisions
- Persistent staging (latest valid version per key) so facts for affected orders can be rebuilt.
- Shipping is allocated per line (largest line absorbs rounding) and excluded from revenue.
- DQ results are written through an autocommit connection so they survive publish rollback.
- Materialized views refreshed CONCURRENTLY inside the publish transaction (atomic with facts).
- marts.fn_* date bounds are INCLUSIVE; the dashboard passes an inclusive end (`ei`) to them.
- Late-arriving dimension changes are quarantined (LATE_ARRIVING_CHANGE), never back-dated.
- docs/DATA_DICTIONARY.md, SQL_QUERY_CATALOG.md, DATA_QUALITY_CHECKS.md are generated
  (`python scripts/generate_docs.py`) — regenerate after schema/library changes.

## Known issues
- Benchmarks were measured on a laptop under Docker Desktop; absolute timings are machine-specific.
- Port 8501 on this machine is used by another project, so the local dashboard runs on 8502 (`.env`).
