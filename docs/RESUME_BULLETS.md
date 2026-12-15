# Resume bullets

Every figure below comes from a recorded run on 2026-12-15: `datapulse status`, `datapulse benchmark`,
`datapulse evidence` and `pytest`. Re-run those commands before quoting numbers from a different dataset.

**DataPulse — SQL-first data warehouse & BI platform** (PostgreSQL 16, PL/pgSQL, Python, Streamlit, Docker, GitHub Actions)

- Designed a PostgreSQL 16 star-schema warehouse (raw → staging → warehouse → marts) that loads ~100k synthetic
  e-commerce order items. Customer and product history uses SCD Type 1/Type 2 with point-in-time fact keys, enforced
  by exclusion constraints and 18 critical SQL data-quality checks that roll back any invalid publication.
- Built an incremental, idempotent ETL pipeline with checksum-verified batches: replays are skipped and conflicting
  re-sends rejected. An advisory lock admits a single loader, and failed loads roll back atomically while the failure
  record is kept. It quarantined exactly the 123 injected defective records, and every order-item row reconciled from
  source CSV to warehouse.
- Benchmarked 5 analytical queries with `EXPLAIN (ANALYZE, BUFFERS)` on a 1M-row benchmark copy of the fact table
  (median of 7 runs, identical result sets verified). A materialized aggregate cut 141.9 ms to 0.06 ms, a sargable
  rewrite gave 3.8× and a foreign-key index 4.5×. The project is covered by 97 automated tests, including
  hand-verified financial totals.

## Short version (one line)

Built a PostgreSQL 16 data warehouse with SCD2 history, an idempotent incremental ETL with a SQL data-quality gate,
28 documented analytical queries, a Streamlit BI dashboard and measured query optimisation (97 passing tests).
