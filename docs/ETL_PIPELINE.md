# ETL pipeline

## Batch contract

Each batch is a directory `batch_NNN/` containing the 8 entity CSVs and a `manifest.json`. The manifest is
validated by a Pydantic model in `etl/validation/schemas.py` and contains:
- `batch_id` and `sequence_no`;
- `profile` and the extraction timestamp `extracted_at`;
- for every file: row count, sha256 and exact header;
- `content_checksum`, a sha256 over the per-file hashes;
- `expected_rejections`, the defects the generator injected deliberately (used only by tests and the evidence report).

Extraction (`etl/extraction/batch.py`) rejects the batch before any database write if:
- the manifest is missing or invalid;
- a file is missing, has a different sha256, or has a different header;
- the declared row count does not match the file;
- the recomputed content checksum differs.

Rows with the wrong number of columns are not loaded into raw. They are collected and quarantined as
`MALFORMED_ROW` with their line number.

## Steps

| # | step | function | transaction |
|---|---|---|---|
| 0 | acquire loader lock | `pg_try_advisory_lock` | session |
| 1 | classify batch | `ops.batch_manifest` lookup | — |
| 2 | register manifest, COPY files | `etl/ingestion/raw_loader.py` | **txn 1** |
| 3 | stage reference data | `staging.stage_regions/channels/categories/suppliers` | **txn 2** |
| 4 | stage customers, products | `staging.stage_customers/products` | txn 2 |
| 5 | stage orders, items | `staging.stage_orders/order_items` | txn 2 |
| 6 | reference dimensions | `warehouse.load_reference_dims` | txn 2 |
| 7 | SCD dimensions | `warehouse.load_dim_customer`, `load_dim_product` | txn 2 |
| 8 | facts | `warehouse.load_fact_sales` | txn 2 |
| 9 | quality gate | `ops.evaluate_quality_checks` | txn 2 |
| 10 | refresh marts | `ops.refresh_marts()` (CONCURRENTLY) | txn 2 |
| 11 | mark manifest PUBLISHED, commit | — | txn 2 |

Every step is timed into `ops.etl_step_log`. The per-entity counts (received / valid / rejected / duplicates /
inserted / updated / unchanged) returned by each SQL function go to `ops.batch_entity_stats` and are summed into
`ops.etl_run`.

## Validation rules (staging)

Each `stage_*` function types the raw text with safe parsers (`staging.try_numeric`, `try_timestamptz`, ...), then
evaluates rules in a fixed order inside one `CASE`. **The first failing rule wins**, and its output is
`'CATEGORY|reason'`:

| category | examples |
|---|---|
| MISSING_REQUIRED_FIELD | empty id, name, timestamp or amount |
| MALFORMED_NUMERIC | `"12,5O"`, `"abc"` where a decimal is required |
| INVALID_DATE | non-ISO timestamp, missing offset, `updated_at` after extraction time, date outside calendar |
| INVALID_FORMAT | malformed email |
| NEGATIVE_AMOUNT | price, discount, cost or shipping < 0 |
| INVALID_QUANTITY | quantity not in 1…10,000 |
| UNSUPPORTED_VALUE | unknown status, segment, channel category |
| MISSING_FOREIGN_KEY | unknown customer, product, order, state, channel, category, supplier (checked against staging, so parents from earlier batches count) |
| BUSINESS_RULE_VIOLATION | discount > gross, order before registration or product creation, `updated_at` < `order_ts` |
| DUPLICATE | same business key more than once in the batch: newest `updated_at` kept, ties by first `raw_id`; the others rejected |
| STALE_RECORD | transaction version older than the stored one (ignored, warning DQ104) |
| CONFLICTING_VERSION | same `updated_at` as the stored version but different content |
| LATE_ARRIVING_CHANGE | dimension change dated before the current version's `effective_from` |
| MALFORMED_ROW | wrong column count (from extraction) |

Rejected rows go to `ops.rejected_record` with:
- the batch and run;
- the entity and source id;
- `raw_id` and the source line;
- the category and the human-readable reason;
- the **original values as jsonb**;
- the rejection timestamp.

Valid rows are upserted into staging only when `row_hash` changed (`ON CONFLICT ... DO UPDATE ... WHERE
row_hash IS DISTINCT FROM`). Inserted versus updated counts come from `RETURNING (xmax = 0)`.

An order rejected in this batch makes its items `MISSING_FOREIGN_KEY` ("unknown or quarantined order_id"). The
warehouse therefore never holds an item without its order.

## Dimension loading

- **Reference dims:** SCD1 upserts. The category hierarchy is computed with a recursive CTE
  (`WITH RECURSIVE ... CYCLE category_id SET is_cycle`); DQ016 fails on any cycle.
- **`load_dim_customer` / `load_dim_product`**, for each key whose staging row changed in this batch:
  1. new key → insert version 1;
  2. SCD1 attributes → overwrite on **every** version (a corrected email is corrected in history too);
  3. Type-2 hash differs from the current version → close the current version at the change time
     (`effective_to = updated_at`, `is_current = false`) and insert version n + 1 from that instant;
  4. re-key facts with `order_ts >= effective_from` of the new version. For products, `unit_cost`, `cogs_amount`
     and `gross_profit_amount` are recomputed with the new version's cost.

### Late-arriving dimension policy

A customer/product change whose `updated_at` is **older than** the version already stored would require
inserting a version into the middle of existing SCD2 history and re-keying facts that were already published. DataPulse does not do that silently. Staging quarantines such records as
`LATE_ARRIVING_CHANGE` (same `updated_at` but different content: `CONFLICTING_VERSION`), surfaced by warning
DQ103, and the warehouse history stays consistent. A deliberate back-dated
correction would be a separate, audited operation (see Limitations in the README). SCD1-only corrections are
always applied.

## Fact loading

`warehouse.load_fact_sales(batch_id)`:
1. collects every order touched by the batch (new or changed order header or item);
2. rebuilds **all** lines of those orders from staging, so a header-only change such as a status update or a new
   shipping fee updates every line;
3. resolves dimension keys point-in-time:
   `c.customer_id = o.customer_id AND o.order_ts >= c.effective_from AND o.order_ts < c.effective_to`;
4. computes the measures and the shipping allocation with window functions (`sum() OVER (PARTITION BY order_id)`,
   `row_number()` for the remainder line);
5. upserts on `order_item_id` with an `IS DISTINCT FROM` guard and counts inserts versus updates.

Facts are never deleted, and the ETL role has no DELETE privilege on the warehouse. Cancellations and refunds are
status updates.

## Incremental behaviour and idempotency

| state found in `ops.batch_manifest` | action | run status |
|---|---|---|
| none | ingest + publish | SUCCEEDED / FAILED |
| PUBLISHED, same checksum | nothing | SKIPPED |
| any status, **different checksum** | nothing | REJECTED (`deliver corrections as a new batch_id`) |
| INGESTED or FAILED, same checksum | re-run publish from the stored raw rows | SUCCEEDED / FAILED |
| previous sequence number never received | nothing | REJECTED (ordering guard) |

A legitimate correction (a changed price, a status change, a corrected quantity) arrives as a new version of the
record in a **later batch** with a newer `updated_at`:
- the staging upsert replaces the stored version;
- the fact rebuild updates the affected lines;
- `REFRESH MATERIALIZED VIEW CONCURRENTLY` recomputes the aggregates in the same transaction.

The incremental scenario, with numbers captured from the database, is in
[evidence/incremental_load_evidence.md](evidence/incremental_load_evidence.md).

## Failure handling

- Any exception in txn 2 rolls back staging, dimensions, facts, mview refresh and manifest status together.
- `OpsLog` writes on its own autocommit connection:
  - the run row (`FAILED`, error class, first line of the message, full detail);
  - the step log up to the failing step;
  - the DQ results that caused a gate failure;
  - the manifest status `FAILED`.
- `load_batch(..., fail_after_step=...)` (a function parameter used only by tests and `datapulse evidence`, not exposed on the CLI) injects a failure after a named step to prove the above.
- A failed run is never marked successful; a retry is a new run row.

## Concurrency

`pg_try_advisory_lock(<constant key>)` on the ETL session admits one loader. A second `datapulse load` while one is
running ends immediately with `REJECTED: Another DataPulse ETL run holds the loader lock`. The lock is released on
commit, on error, and automatically when the session ends.

## Full refresh

`datapulse load-all --full-refresh --yes-destroy-dev-data` and `datapulse db reset --yes-destroy-dev-data` drop and
rebuild the DataPulse schemas. Both refuse to run without the flag. They also refuse databases whose name does not
start with `datapulse`. They only drop the DataPulse schemas (`raw`, `staging`, `warehouse`, `marts`, `ops`), never the database or other schemas.
