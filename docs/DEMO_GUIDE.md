# Demo guide

## Before the demo (about 2 minutes, once)

```powershell
docker compose up -d db
datapulse demo --profile standard      # init + generate + load 3 batches + replay check (~1 min)
datapulse benchmark                    # optional: refresh saved benchmark results (~1 min)
streamlit run dashboard/app.py --server.address 127.0.0.1
```

Keep a terminal open next to the browser, with the dashboard on **Executive Overview** and the date range set to
the full history.

## Three-minute script

**0:00 – 0:20 · The problem.**
"Operational e-commerce databases answer *what is true now*. They can't answer *what was true when we sold it*. That
covers which segment a customer had at the time, or what a product cost that month. DataPulse is a SQL-first
warehouse in PostgreSQL 16 that ingests batches, validates and quarantines bad records, keeps history with SCD
Type 2, and serves governed metrics to this dashboard. The data is synthetic Indian e-commerce data in rupees."

**0:20 – 0:50 · Executive Overview.**
Point at the KPI row.
"Recognized revenue counts only delivered lines; cancelled and refunded orders are excluded by a status policy table.
Average order value divides by *distinct* completed orders, not order lines. All of this is computed by one SQL
function, `marts.fn_kpi_summary`, and the filters in the sidebar are bind parameters to it." Change the region
filter and show the KPIs update.

**0:50 – 1:20 · Customer Intelligence → SCD2.**
Scroll to *Historical customer changes (SCD Type 2)* and pick a customer with more than one version.
"This customer moved from Standard to Premium. The old version was closed and a new one opened, using half-open
validity intervals. An exclusion constraint makes overlaps impossible. Facts keep pointing at the version valid at
order time, so earlier revenue stays attributed to Standard." Then show the cohort heatmap: "The latest, incomplete
month is excluded, so retention isn't understated."

**1:20 – 1:55 · Incremental load and idempotency (terminal).**
```powershell
datapulse load data/generated/standard/batch_001
datapulse status
```
"Replaying a published batch is SKIPPED: checksum identical, nothing written. A batch id reused with different
content is REJECTED. Two loaders are serialised by an advisory lock. A failure rolls back the whole publication but
the failure record survives, because it is written on a separate autocommit connection. All of these were captured
with real numbers in `docs/evidence/`."

**1:55 – 2:25 · Data Quality and ETL Operations.**
"Batch 3 contained deliberate defects: duplicates, invalid dates, negative amounts, missing foreign keys. Exactly
the 123 declared bad records were quarantined with a category, a reason and the original values. Eighteen critical
SQL checks gate every publication. If one fails, nothing is published. These two warnings are source problems, not
warehouse problems." Switch to ETL Operations: run durations and per-entity inserted, updated and rejected counts.

**2:25 – 2:50 · SQL Performance Lab.**
"Benchmarks run with `EXPLAIN ANALYZE BUFFERS` on an isolated, 10× replicated copy of the fact table (one million
rows). Each comes with the plan before and after. Two examples: the non-sargable `date_trunc` filter versus a range
on the date key gives 3.8×, and the date-range index gives only 1.35× even though buffers drop 98%, because the
distinct count dominates. I report medians over 7 runs and the limitations." Run a library query with *EXPLAIN*
ticked.

**2:50 – 3:00 · Close.**
"Everything is tested: 97 tests, including hand-calculated financial totals, rollback, locking and injection
attempts, run in GitHub Actions against a PostgreSQL service container."

## Likely follow-up questions

See [INTERVIEW_GUIDE.md](INTERVIEW_GUIDE.md). The ones most likely here: why a star schema, why the order-item
grain, how late-arriving changes are handled, and why a materialized view is acceptable for this data.
