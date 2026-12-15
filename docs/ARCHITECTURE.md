# Architecture

## Layers

```mermaid
flowchart TB
    subgraph SRC["Source (synthetic)"]
        GEN["etl/generator<br/>seeded, 3 batches"] --> FILES["batch_NNN/*.csv<br/>manifest.json"]
    end
    subgraph PY["Python orchestration (etl/)"]
        EXT["extraction<br/>manifest contract, sha256, headers"]
        ING["ingestion<br/>COPY into raw"]
        ORC["orchestration<br/>lock, transactions, DQ gate, ops log"]
    end
    subgraph PG["PostgreSQL 16 — database datapulse"]
        RAW[("raw")] --> STG[("staging")] --> WH[("warehouse")] --> MARTS[("marts")]
        OPS[("ops")]
    end
    FILES --> EXT --> ING --> RAW
    ORC -->|"CALLs SQL functions"| STG
    ORC -.->|autocommit| OPS
    MARTS --> DASH["Streamlit dashboard<br/>datapulse_reader (read-only)"]
    MARTS --> CLI["datapulse analytics run"]
```

| Layer | Owner | Contents | Rules |
|---|---|---|---|
| `raw` | ETL writer | 8 landing tables, all columns `text` plus `raw_id`, `batch_id`, `source_file`, `source_row_number`, `ingested_at` | append-only per batch; never cleaned; enables replay and audit |
| `staging` | ETL writer | 8 typed tables holding the **latest valid version per business key** plus `row_hash`, `last_batch_id` | validation functions `staging.stage_*` decide valid/reject/stale/late; upsert only when content changed |
| `warehouse` | ETL writer (no DELETE) | conformed dimensions + `fact_sales` | SCD1/SCD2 maintenance, point-in-time keys, constraints as the final safety net |
| `marts` | analytics reader (SELECT/EXECUTE) | 32 views, 3 materialized views, 3 SQL metric functions | the **only** schema BI consumers see; metrics defined once in SQL |
| `ops` | ETL writer | manifests, runs, steps, entity stats, rejects, DQ catalogue/results, refresh log, migrations | written outside the warehouse transaction so failures are never lost |

## Data flow of one batch

```mermaid
sequenceDiagram
    participant CLI as datapulse load
    participant OPS as ops (autocommit conn)
    participant DB as warehouse txn conn
    CLI->>OPS: start_run(LOAD)
    CLI->>DB: pg_try_advisory_lock(loader)
    alt lock busy
        CLI->>OPS: finish_run(REJECTED)
    end
    CLI->>CLI: extract + verify checksums
    CLI->>OPS: batch state? NEW / REPLAY / RETRY / CONFLICT
    Note over CLI,DB: Txn 1 (NEW only): manifest INGESTED + COPY raw.*, COMMIT
    Note over CLI,DB: Txn 2: stage_* → load_reference_dims → load_dim_customer/product → load_fact_sales
    CLI->>DB: ops.evaluate_quality_checks(batch)
    alt any CRITICAL fails
        CLI->>DB: ROLLBACK
        CLI->>OPS: DQ results + manifest FAILED + run FAILED
    else all critical pass
        CLI->>DB: ops.refresh_marts() + manifest PUBLISHED, COMMIT
        CLI->>OPS: finish_run(SUCCEEDED, counts)
    end
```

## Key decisions

**OLTP vs OLAP.** The source model is normalised for writes: orders and items are separate, customers are
current-state only. Analytics need history, wide scans and aggregation. The warehouse is a separate schema with
denormalised dimensions and a narrow fact. It is optimised for `GROUP BY` over many rows, not for single-row updates.

**Star schema instead of the normalised operational model.** One join hop from the fact to every descriptive
attribute keeps queries simple and gives the planner predictable hash joins. Category paths and supplier names are
denormalised into `dim_product`, so analysts never walk the hierarchy. The adjacency list remains available in
`dim_category` for recursive roll-ups.

**Fact grain = order item.** This is the lowest grain the source offers. Order-level questions are answered with
`count(DISTINCT order_id)`, and `order_id` is kept as a degenerate dimension. A coarser order-grain fact would make
product analysis impossible. The order-level shipping fee is allocated to lines deterministically: pro rata to
gross sales, rounding remainder to the largest line, ties broken by `order_item_id`. It is excluded from revenue, so
summing lines never double counts it.

**SQL-first transformations.** Validation, deduplication, SCD logic, fact building, DQ checks and metrics are
PL/pgSQL or SQL functions under version control (`sql/`). Python never loops over rows. It calls one function per
step and records timings. This keeps logic close to the data, makes every rule reviewable as SQL, and lets the
engine do set-based work: the first standard batch (79,864 order items) loaded end to end in 27.7 s on a laptop (run #1 in `ops.etl_run`).

**Persistent staging.** Staging keeps the latest valid version of every key across batches, not just the current
batch. Incremental validation can then check foreign keys against previously delivered parents (an order in batch 3
for a customer from batch 1). Stale or late versions are detected by comparing `updated_at`, and unchanged
re-deliveries are skipped through `row_hash`.

**Two transactions per batch.** Raw ingestion commits first, so a failed publish can be retried from the stored
raw rows without re-reading files. Publication (staging → warehouse → DQ → mview refresh → manifest) is one
transaction: either the whole batch is visible or none of it. Run logs use a separate autocommit connection, so a
rollback cannot erase the failure record.

**Idempotency** rests on four mechanisms:
- the batch identity is `batch_id` + sha256 content checksum (`ops.batch_manifest`);
- business keys are unique at every layer (`order_item_id` unique in the fact);
- upserts use `IS DISTINCT FROM` guards, so a replay updates nothing;
- a published batch is skipped before any work starts.

**SCD2 with point-in-time keys.** The fact stores the surrogate key of the version valid at `order_ts`, so
historical attribution is a plain join. When a new version opens, only facts dated at or after its
`effective_from` are re-keyed. `EXCLUDE USING gist (customer_id WITH =, tstzrange(...) WITH &&)` makes overlapping
versions physically impossible, and DQ009 additionally proves there are no gaps.

**Index selection.** The production fact has B-tree indexes on `order_id` (fact rebuild per order),
`order_date_key` (covering, with the measures the date-range queries need), `customer_key` and `product_key` (FK
lookups, re-keying). The dimensions have partial unique indexes on the current row and `(business_key,
effective_from)` lookup indexes. Every index was justified by a measured benchmark (see PERFORMANCE_BENCHMARKS.md)
or by a load step that searches on that column.

**Materialized views** are used only where aggregation over the whole fact is reused many times by the dashboard:
- `mv_monthly_revenue` (month × region × channel);
- `mv_product_summary`;
- `mv_customer_summary` (one row per customer, feeding RFM and top customers).

Each has a unique index so it can be refreshed `CONCURRENTLY` (readers are never blocked). The refresh runs inside
the publishing transaction, so they are exactly as fresh as the last published batch. Every refresh is logged in
`ops.mview_refresh_log`, and the dashboard shows that timestamp ("as of last load"), never "real-time".

**Concurrency control.** A session-level advisory lock (`pg_try_advisory_lock`) admits one loader. A second loader
fails fast with REJECTED instead of queuing. This covers all loaders that use the CLI. Unique and exclusion
constraints protect the data even against a writer that bypasses the lock.

## Extending the platform

| Technology | How it would plug in |
|---|---|
| **Airflow / Dagster** | one task per batch calling `load_batch()`; the advisory lock and manifest already make retries safe; sensors on the landing folder |
| **dbt** | move `sql/marts` into dbt models (views + incremental materializations) and the DQ catalogue into dbt tests; keep staging/SCD functions as pre-hooks or migrate to snapshots |
| **Kafka / Debezium** | CDC topics → micro-batches written to `raw` with a batch id per offset range; the rest of the pipeline is unchanged |
| **Spark** | only if a single node can no longer hold the fact; the SQL is ANSI-leaning apart from PL/pgSQL wrappers |
| **Partitioning** | range-partition `fact_sales` by `order_date_key`; unique keys must then include the partition key (`(order_item_id, order_date_key)`), and order re-dating needs a delete+insert path |
