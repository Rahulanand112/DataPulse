# SQL performance benchmarks

Every number on this page was produced by `datapulse benchmark` (`etl/benchmark/runner.py`) at
**2026-12-15T16:27:20Z**. Raw data: [`benchmarks/results/benchmark_results.json`](../benchmarks/results/benchmark_results.json).
Full report with per-run detail: [`BENCHMARK_REPORT.md`](../benchmarks/results/BENCHMARK_REPORT.md). Plans:
`benchmarks/execution_plans/B*_{baseline,optimized}.txt`. SQL: `benchmarks/queries/`.

## Method

1. **Isolation.** The runner builds a separate `bench` schema:
   - the dimensions are copied with their primary keys;
   - `fact_sales` is replicated **10×** from the warehouse: 101,665 → **1,016,650 rows**, 180 MB heap, ordered by `order_id`, primary key only.
   
   The production `warehouse` schema, its constraints and its indexes are never modified. The `bench` schema is
   dropped at the end.
2. **Statistics.** `VACUUM ANALYZE` after the build and after every index or materialized-view change.
3. **Per benchmark:**
   1. define the workload;
   2. run the baseline 2× as warm-up, then 7× timed with `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`;
   3. save the text plan;
   4. apply **one** optimisation;
   5. `ANALYZE`, then warm-up and time the optimised query the same way;
   6. compare the md5 of both full result sets (must be equal);
   7. drop the optimisation, so the next benchmark starts from a clean heap.
   
   B5 creates its index *before* the baseline, so it measures the query rewrite alone.
4. **Reported:**
   - median, min, P90 and standard deviation of the execution time;
   - planning time;
   - actual rows;
   - scan node types;
   - shared buffers hit and read;
   - index sizes;
   - a cache note from the first (cold-ish) warm-up run.
5. **Settings:** `jit = off` (JIT compilation noise otherwise dominates queries of tens of milliseconds),
   `shared_buffers = 256MB`, `work_mem = 16MB`, `max_parallel_workers_per_gather = 2`, `random_page_cost = 4`.

## Results

| id | workload | optimisation | baseline median (min–P90) | optimised median (min–P90) | speed-up | buffers hit+read | plan change |
|---|---|---|---|---|---|---|---|
| B1 | revenue, orders, units for one month | `(order_date_key) INCLUDE (status_code, net_sales_amount, quantity, order_id)`, 61 MB | 44.385 ms (44.128–44.518) | 32.859 ms (32.304–33.017) | 1.35× | 20,342 → 306 | Seq Scan → Index Only Scan |
| B2 | full history of the most active customer (6,080 lines) | index on `fact_sales(customer_key)` 7.1 MB + `dim_customer(customer_id)` 232 kB | 44.769 ms (44.207–44.921) | 9.967 ms (9.868–10.087) | 4.49× | 39,527 → 18,648 | Seq Scan + hash join → Bitmap Index/Heap Scan |
| B3 | department/category revenue for one quarter | composite `(order_date_key, status_code) INCLUDE (product_key, net_sales_amount)`, 49 MB | 39.315 ms (38.705–40.393) | 15.506 ms (15.275–15.596) | 2.54× | 20,333 → 790 | Seq Scan → Index Only Scan |
| B4 | revenue by region × month, all history (180 rows) | materialized aggregate `mv_region_month`, 16 kB | 141.910 ms (135.458–144.931) | 0.061 ms (0.059–0.065) | 2,326× | 20,478 → 2 | 3 Seq Scans + hash agg → Seq Scan of 180 rows |
| B5 | one month via `date_trunc('month', order_ts AT TIME ZONE ...)` | rewrite to `order_date_key BETWEEN` (index from B1 present in both) | 106.025 ms (101.422–110.171) | 27.844 ms (27.688–28.258) | 3.81× | 20,305 → 290 | Seq Scan (index unusable) → Index Only Scan |

All five optimised result sets were identical to their baselines.

## Interpretation

- **B1: a large I/O cut does not mean a large speed-up.** The covering index cuts buffer accesses by 98.5%, but the
  query still does `COUNT(DISTINCT order_id)` over roughly 40k index entries, and that sort/hash dominates. The
  honest gain is 1.35×. A plain non-covering index would not even beat the parallel sequential scan at this
  selectivity.
- **B2: selective lookups are where B-tree indexes shine.** Without an index on the foreign key, every request
  scans 1M rows. With it, a bitmap scan reads only that customer's heap pages. The gain is "only" 4.5× because the
  10× replication gives this customer 6,080 lines spread across many pages (18,648 buffers). In the unreplicated
  warehouse a customer has a few hundred lines.
- **B3: composite and covering index for a range plus filter.** Filtering on date range and status and reading the
  measures from the index avoids the heap. The result varied between about 1.2× and 2.5× across repeated runs on
  the same day, depending on whether the planner parallelised the baseline. The 2.54× above is one run, not a
  guarantee.
- **B4: pre-aggregation trades freshness for speed.** The cost moves to `REFRESH MATERIALIZED VIEW`, which happens
  once per published batch. That is acceptable because the data changes only per batch, and the dashboard labels
  the data "as of last load". The production marts use the same pattern (`mv_monthly_revenue`).
- **B5: sargability matters more than indexes.** With the same index present, wrapping the column in a function
  forces a full scan. Rewriting the predicate as a range on the indexed key makes it usable. An expression index
  would be the alternative, if the expression is stable.
- **Sequential scans are not always bad.** For queries that read most of the table (full-history aggregates
  without a materialized view), PostgreSQL correctly prefers a parallel sequential scan. The runner does not force
  index use (`enable_seqscan` is never changed).

## Cached versus uncached

Timed runs follow two warm-up runs, so they measure a **warm** cache (shared_buffers + OS page cache). The first
warm-up run of each baseline read 12,744–17,920 blocks from outside shared_buffers, and those runs are reported
separately as cache notes. For example, B4's first baseline run took 156.725 ms with 14,024 blocks read, against a
141.910 ms warm median. The OS page cache cannot be dropped from inside the Docker Desktop VM without
administrator rights, so truly cold-disk timings were not measured.

## Limitations

- One machine: a Windows laptop running Docker Desktop (WSL2), with other containers running. Only the before/after
  ratios on the same machine are meaningful; absolute times will differ elsewhere.
- The 10× replication repeats real rows with new surrogate keys. Value distributions are realistic, but
  correlations such as "each order appears 10 times" make some aggregates easier to compress than truly unique
  data would.
- The large ETL profile (~1M generated order items) was never executed, because of limited disk space on the
  development machine. The 1,016,650-row bench table is a 10× replica of the standard warehouse, not ETL output.
- 7 timed runs per query: medians are stable (P90 within about 5% of the median for most cases), but this is not a
  statistically rigorous study.
- Index maintenance cost on writes was not measured. The production indexes were chosen to keep the number on the
  fact small (4 secondary indexes).

## Production indexes chosen from these results

`sql/migrations/V006__fact_indexes.sql`:
- `ix_fact_sales_date` (covering, B1/B3/B5);
- `ix_fact_sales_customer` (B2, plus SCD2 re-keying);
- `ix_fact_sales_product` (product drill-down, plus re-keying);
- `ix_fact_sales_order` (rebuilding all lines of a changed order during incremental loads).

Dimension lookups use `(business_key, effective_from)` plus partial unique indexes on the current row.
