# Data-quality framework

DataPulse guards quality in three layers:

1. **Contract checks** in Python before anything touches the database. They cover the manifest schema, file sha256
   values, exact headers, row counts and the column count of every CSV row (`etl/extraction`).
2. **Record-level validation** in SQL during staging. Each record either passes or is quarantined with a category
   and reason (see [ETL_PIPELINE.md](ETL_PIPELINE.md#validation-rules-staging)).
3. **Dataset-level checks** in SQL after the warehouse load, stored in `ops.dq_check`. They are evaluated inside the
   publishing transaction by `ops.evaluate_quality_checks(batch_id)`.

## Check catalogue

There are 23 checks: **18 CRITICAL** and **5 WARNING**. The full list with rules is generated from the database in
[DATA_QUALITY_CHECKS.md](DATA_QUALITY_CHECKS.md).

| category | checks | severity |
|---|---|---|
| uniqueness / idempotency | DQ001 unique fact per order item, DQ015 each batch published once, all facts from known batches | CRITICAL |
| completeness | DQ002 required fact fields | CRITICAL |
| referential integrity | DQ003 no orphan dimension references, DQ016 acyclic, complete category tree | CRITICAL |
| validity | DQ004 non-negative money, DQ005 positive quantity, DQ006 governed status, DQ007 date key = IST date of `order_ts` and no future timestamps | CRITICAL |
| SCD2 | DQ008 one current version, DQ009 contiguous non-overlapping versions, DQ017 point-in-time keys | CRITICAL |
| accuracy | DQ010 gross/net arithmetic, DQ011 cost/COGS/profit against the referenced version, DQ012 shipping allocation sums to the fee | CRITICAL |
| reconciliation | DQ013 staging ⇄ warehouse (count, quantity, net value per item), DQ014 every raw row accounted for (staged or rejected), DQ018 current dimension = latest staged attributes | CRITICAL |
| source quality | DQ101 rejected records, DQ102 entity rejection rate > 5%, DQ104 stale transaction versions | WARNING |
| history | DQ103 late or conflicting dimension changes quarantined | WARNING |
| freshness | DQ105 latest order more than 3 days older than the extraction time | WARNING |

### How a check is written

Every check is a SQL statement that receives the batch id as `$1` and returns **one row**:

```sql
-- DQ012 shipping_allocation_reconciles (verbatim from sql/quality/R__70_data_quality_checks.sql)
SELECT count(*)::bigint, jsonb_build_object('sample', jsonb_path_query_array(coalesce(jsonb_agg(k), '[]'), '$[0 to 4]'))
    FROM (SELECT f.order_id AS k FROM warehouse.fact_sales f
          JOIN staging.orders o ON o.order_id = f.order_id
          GROUP BY f.order_id, o.shipping_fee
          HAVING sum(f.allocated_shipping_amount) <> o.shipping_fee) v
```

The first column is the violation count, and the second is JSON diagnostics (here, up to five offending order ids).
`ops.evaluate_quality_checks` runs each enabled check with `EXECUTE ... USING` and stores a row in `ops.dq_result`
containing:
- the check id and name, and the severity;
- the batch and run;
- PASS/FAIL and the violation count;
- the diagnostics;
- the execution timestamp.

### Critical versus warning

- A **critical** failure means the warehouse would be wrong (duplicate fact, broken history, wrong money). The
  pipeline raises `CriticalQualityError` and the publishing transaction rolls back. The DQ results, the `FAILED`
  manifest and the run row are written on the autocommit ops connection, so they survive the rollback and the
  dashboard can show why.
- A **warning** means the *source* was imperfect but the warehouse is still correct: the bad records were
  quarantined. Publication continues, and the warning is reported on the Data Quality page.

The test `test_critical_quality_failure_blocks_publication` inserts an always-failing critical check and proves that
nothing is published.

## Demonstration with the malformed batch 3

The generator injects a fixed, declared set of defects into batch 3 and records them in
`manifest.json → expected_rejections`. The standard profile, loaded on 2026-12-15 (run #3), quarantined **123
records**, exactly the declared set:

| entity | category | rejected |
|---|---|---|
| customers | LATE_ARRIVING_CHANGE | 3 |
| customers | MISSING_REQUIRED_FIELD | 3 |
| customers | DUPLICATE | 2 |
| customers | MISSING_FOREIGN_KEY | 2 |
| orders | INVALID_DATE | 4 |
| orders | UNSUPPORTED_VALUE | 3 |
| orders | MISSING_FOREIGN_KEY | 3 |
| orders | NEGATIVE_AMOUNT | 2 |
| orders | MISSING_REQUIRED_FIELD | 2 |
| orders | MALFORMED_NUMERIC | 2 |
| order_items | MISSING_FOREIGN_KEY | 38 |
| order_items | DUPLICATE | 25 |
| order_items | INVALID_QUANTITY | 10 |
| order_items | NEGATIVE_AMOUNT | 8 |
| order_items | MALFORMED_NUMERIC | 8 |
| order_items | BUSINESS_RULE_VIOLATION | 3 |
| order_items | MISSING_REQUIRED_FIELD | 3 |
| order_items | MALFORMED_ROW | 2 |

Order-item accounting across all three batches: 101,784 generated rows = 101,665 warehouse facts + 97 quarantined
order-item rows (95 rejected in staging + 2 malformed CSV lines) + 22 later versions of already-loaded items (7
corrections applied in batch 2, 15 identical re-deliveries in batch 3). See the reconciliation table in the README.

Most of the 38 order-item `MISSING_FOREIGN_KEY` rows are lines of orders quarantined in the same batch, so no
order item can enter the warehouse without its order.

DQ results for that run: **21 of 23 checks passed**, and all 18 critical checks passed. The two failures are the
intended warnings: DQ101 (123 rejected records) and DQ103 (3 late-arriving customer changes). DQ102 passed because no
entity exceeded a 5% rejection rate at the standard size; on the small profile it fails, because the same fixed
defect count is a larger share of the data.

`marts.v_reconciliation` compares the source (staging) with the warehouse after the load. Order items 101,665 =
101,665; orders 49,329 = 49,329; net sales ₹507,536,504.45 = ₹507,536,504.45; units 165,395 = 165,395; shipping
₹400,842.00 = ₹400,842.00; current customers 9,000 = 9,000; current products 600 = 600.

## Where to see it

- `datapulse quality [--batch-id ID]`: re-runs every check read-only and stores the results.
- `datapulse analytics run rejection_breakdown` and `source_reconciliation`.
- Dashboard → Data Quality: KPIs, critical banner, check table with diagnostics, outcome trend per run, rejection
  categories, a redacted sample of rejected records, and reconciliation.
- The tests in `tests/integration/test_handmade_warehouse.py` assert the exact quarantine counts of the hand
  fixture, the stored original values and the reasons.
