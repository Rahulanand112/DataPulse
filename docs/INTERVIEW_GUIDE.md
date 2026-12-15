# Interview guide — DataPulse

30 questions an interviewer could ask about this project, with answers grounded in what is actually implemented.
File references let you show the code.

---

### Joins

**1. Which join types does the project use, and why each?**

- `INNER JOIN` from the fact to its dimensions. Every fact must have every dimension, and DQ003 guarantees it.
- `LEFT JOIN` where absence is information: customers who never bought (`never_purchased.sql`, a LEFT JOIN anti-join counting rows where the buyer side `IS NULL`), and status lookups where a staged row may not exist yet.
- `FULL JOIN` in reconciliation (DQ013), to find rows present on only one side: staged but not published, or published but no longer staged.

**2. How does the point-in-time ("as-of") join work?**

`JOIN dim_customer c ON c.customer_id = o.customer_id AND o.order_ts >= c.effective_from AND o.order_ts <
c.effective_to` (`R__60_load_fact_sales.sql`). Because intervals are half-open and cannot overlap (exclusion
constraint), exactly one version matches. The key is resolved **once at load time** and stored in the fact, so
queries join on the surrogate key alone.

### Window functions

**3. Give examples of window functions solving real problems here.**

- `LAG` for month-over-month and year-over-year growth (`monthly_growth.sql`).
- `sum(...) OVER (ORDER BY order_date)` for running revenue, and `avg(...) OVER (ORDER BY order_date ROWS BETWEEN 6
  PRECEDING AND CURRENT ROW)` for a 7-day rolling average, both over an aggregate (`daily_rolling.sql`).
- `NTILE(5)` for RFM scores.
- `ROW_NUMBER` for deterministic de-duplication in staging (`PARTITION BY business key ORDER BY updated_at DESC, raw_id`).
- `sum() OVER (PARTITION BY order_id)` plus `ROW_NUMBER` to allocate shipping and give the rounding remainder to the largest line.

**4. ROW_NUMBER vs RANK vs DENSE_RANK — where does the difference matter?**

- `ROW_NUMBER` always gives exactly N rows per group. `top_products_per_department.sql` uses it with `product_id`
  as the tie-breaker, so the result is deterministic.
- `RANK` leaves gaps after ties (1, 1, 3). `regional_ranking.sql` uses it for the state rank within its region, so
  tied states share a rank.
- `DENSE_RANK` does not leave gaps (1, 1, 2). The same query uses it for the national rank.

For "top N" with ties you choose by business rule. De-duplication must use `ROW_NUMBER` with a complete tie-breaker,
or reruns could pick different rows.

**5. Why must a rolling average use a ROWS frame over a gap-free calendar?**

A `ROWS` frame counts rows, not days. If a day has no sales and no row, "7 preceding rows" spans more than 7 days.
`daily_rolling.sql` builds a calendar spine with `generate_series` and left-joins sales to it, so every day exists
(with revenue 0) and the frame is correct. The
alternative is a `RANGE` frame with an interval.

### CTEs

**6. When do you use a CTE, and when a recursive CTE?**

CTEs structure multi-step logic into named, readable stages, for example cohort → activity → retention, with
`last_complete` excluding the incomplete month. A recursive CTE handles hierarchies of unknown depth: the category
tree (`R__50_load_reference_dims.sql`) builds `category_path` and `level` from an adjacency list, and
`category_tree_rollup.sql` rolls revenue up to every ancestor. `CYCLE category_id SET is_cycle` stops infinite
recursion, and DQ016 fails on a cycle.

**7. Are CTEs optimisation fences in PostgreSQL 16?**

No, not since PostgreSQL 12. Non-recursive CTEs referenced once are inlined unless written `AS MATERIALIZED`. So I use
CTEs for readability without a performance penalty, and add `MATERIALIZED` only to force one-time evaluation.

### Indexing and execution plans

**8. Why are there only four secondary indexes on the fact table?**

Each one serves a measured access path:
- the date range (covering index);
- the customer and product foreign keys (drill-downs, SCD re-keying);
- `order_id` (rebuilding all lines of a changed order).

Every index costs write time and storage. PostgreSQL does not index foreign keys automatically, so I added only the
ones a query or load step actually uses.

**9. What is a covering index and when did it help?**

`INCLUDE` columns let an index-only scan answer the query without visiting the heap, provided the visibility map is
current (after VACUUM). In B1 buffers dropped from 20,342 to 306, but wall time only went from 44.4 to 32.9 ms,
because `COUNT(DISTINCT order_id)` dominated. Lesson: read the whole plan, not just the scan node.

**10. Why did a query keep doing a sequential scan although an index existed (B5)?**

The predicate `date_trunc('month', order_ts AT TIME ZONE 'Asia/Kolkata') = '2026-03-01'` wraps the column in a
function, so it isn't sargable. Rewriting it to `order_date_key BETWEEN 20260301 AND 20260331` made the index usable:
106.0 → 27.8 ms. The alternative is an expression index on exactly that expression.

**11. When is a sequential scan the right plan?**

When a large share of the table qualifies. Random I/O per row then costs more than reading every page in order, and
PostgreSQL can parallelise the scan. Full-history aggregates and small dimensions are scanned sequentially on
purpose. I never set `enable_seqscan = off` in benchmarks, because that measures a plan the planner would not choose.

**12. How did you make benchmark results trustworthy?**

- An isolated `bench` schema (replicated 10× to 1,016,650 rows), so production constraints were untouched.
- `ANALYZE` after every change; JIT off.
- 2 warm-up runs and 7 timed runs; median, min, P90 and standard deviation.
- `EXPLAIN (ANALYZE, BUFFERS)`.
- Equal result hashes before and after.
- Teardown between benchmarks.
- Cache notes from the first run.

The limitations are documented too: one laptop, a warm cache, B3 varying from 1.2× to 2.5× between runs.

### Normalisation and dimensional modelling

**13. Why not query the normalised operational schema directly?**

3NF minimises redundancy for safe writes. Analytics needs history, which operational tables overwrite, and many joins
across large tables. A star schema denormalises the descriptive attributes into a few wide dimensions around a
narrow fact. Queries become one join hop deep, and the planner gets predictable hash joins.

**14. What is the grain of your fact table and why?**

One row per source order item. It is the lowest grain available, so product, category and order-level questions can
all be answered: order level via `count(DISTINCT order_id)`. Declaring the grain first decided that order-level
shipping must be allocated (or excluded) to avoid double counting.

**15. How do you prevent double counting of order-level shipping?**

Shipping is excluded from revenue. For cost-to-serve analysis it is allocated to lines pro rata to gross sales, with
the rounding remainder on the largest line (ties by id), so lines sum exactly to the fee. DQ012 verifies that per
order.

**16. Star vs snowflake for the category hierarchy?**

Hybrid. `dim_product` carries the denormalised category name, department and path, so analysts never join the
hierarchy. `dim_category` keeps the adjacency list for recursive roll-ups. That keeps the common case star-simple.

### ACID and transactions

**17. Where do ACID properties matter in the pipeline?**

- **Atomicity:** the whole publish (staging → dims → facts → DQ → mview refresh → manifest) is one transaction, so a
  batch is either completely visible or not at all.
- **Consistency:** constraints (unique, check, foreign key, exclusion) plus critical DQ checks before commit.
- **Isolation:** readers see the previous committed state during a load, and `REFRESH ... CONCURRENTLY` does not
  block them.
- **Durability:** the manifest is marked PUBLISHED only in the committed transaction.

**18. How is a failure recorded if the transaction rolls back?**

The ops logger uses a second, autocommit connection. Run status, error class and message, step timings, the DQ
results that failed and the `FAILED` manifest status are committed independently. The test
`test_failed_publish_rolls_back_everything_and_failure_is_logged` proves that nothing was published while the
failure record exists.

**19. How do you stop two ETL runs from corrupting each other?**

A session advisory lock: `pg_try_advisory_lock(constant)`. The second loader returns REJECTED immediately instead of
waiting. Unique and exclusion constraints are the backstop even for writers that bypass the CLI.

### ETL and incremental loading

**20. Walk through what happens to one batch.**

1. Extract with Pydantic manifest validation and sha256 checks.
2. Transaction 1: COPY into raw with lineage.
3. Transaction 2: SQL staging validation (quarantine with category, reason and original values), SCD1/SCD2
   dimensions, then the fact rebuild for touched orders.
4. The critical DQ gate, the materialized-view refresh, and COMMIT.

Every step is timed in `ops.etl_step_log`.

**21. How is the load incremental rather than truncate-and-reload?**

- Persistent staging keeps the latest version per key.
- Rows upsert only when `row_hash` changed.
- Dimensions change only for keys staged in this batch.
- The fact loader rebuilds only orders touched by the batch, upserting on `order_item_id` with `IS DISTINCT FROM`
  guards.

The second standard batch inserted and updated only its own records.

**22. What is idempotency here, concretely?**

Running the same input twice leaves the warehouse in the same state. A published batch with the same checksum is
SKIPPED before any work. Even if processing were repeated, the upserts would find nothing distinct. The evidence
report shows an identical warehouse fingerprint (md5 over the facts) after the replay.

**23. What if a batch id is re-sent with different content?**

It is REJECTED: the stored sha256 differs. Silently replacing a published batch would make history unreproducible.
Corrections must arrive as a new batch with newer `updated_at` values. That path is supported: it updates facts and
refreshes the aggregates.

### SCD Type 2

**24. How do you implement SCD2 and guarantee its integrity?**

- Each version carries `effective_from`, `effective_to` (half-open, open end 9999-12-31), `is_current`, `version` and
  `scd2_hash`.
- Changes are detected by comparing hashes of the Type-2 attributes.
- When a change occurs, the current row is closed at the change time and version n+1 is inserted.

Guarantees:
- a partial unique index keeps one current row per key;
- `EXCLUDE USING gist (customer_id WITH =, tstzrange(...) WITH &&)` prevents overlaps;
- DQ009 also detects gaps;
- DQ017 checks every fact's key against the validity window.

**25. Which attributes are Type 1 and which Type 2, and why?**

- Segment, city and state (customers), and price, cost, category and supplier (products) are Type 2. Analysis must
  attribute sales to the value at the time.
- Name, email and registration date are Type 1, because they are corrections: a typo fix should apply to all
  history.

The fixture test shows Standard revenue ₹11,000 and Premium ₹10,500 after the customer upgrade.

**26. What happens with a late-arriving dimension change?**

If a change is older than the stored version, applying it would mean splitting history and re-keying already
published facts. That is unsupported by design. The record is quarantined as `LATE_ARRIVING_CHANGE` and warning DQ103
reports it, so history is never silently corrupted. A deliberate back-dated correction would be a separate, audited
procedure.

### Data quality

**27. How do you distinguish a bad source record from a broken warehouse?**

- Record-level problems are quarantined in staging and reported as WARNING checks; publication continues with the
  valid rows.
- Warehouse-level invariants (unique facts, arithmetic, reconciliation, SCD integrity) are CRITICAL; any failure
  rolls the batch back.

Batch 3 shows both: 123 quarantined rows, and all critical checks passed.

**28. How do you prove the numbers are right, not just consistent?**

A hand-built fixture with totals calculated on paper: revenue ₹13,700 → ₹21,500 → ₹22,500 across three batches,
profit, AOV, shipping split 83.33 / 16.67, and the cohort result. The integration tests assert those exact values
from the marts. Reconciliation then compares staging and the warehouse on counts, units, net sales and shipping
after every load.

### Materialized views and performance

**29. When is a materialized view appropriate, and how do you keep it honest?**

When an expensive aggregate is read far more often than the data changes. Here data changes once per batch. B4: 141.9
→ 0.06 ms. The refresh is `CONCURRENTLY` (it needs a unique index) inside the publishing transaction, so it is exactly
as fresh as the last batch. `ops.mview_refresh_log` records the time, and the dashboard says "as of last load"
instead of implying real time.

**30. What would you change at 100× the data?**

- Range-partition `fact_sales` by month. The unique key must include the partition key, and partition pruning
  replaces most date indexes.
- Make materialized-view refresh incremental: summary tables maintained by the loader, or dbt incremental models.
- Run analytics on a read replica.
- Use BRIN on naturally ordered date columns.
- Move orchestration to Airflow.

Spark only if a single node truly can't cope.
