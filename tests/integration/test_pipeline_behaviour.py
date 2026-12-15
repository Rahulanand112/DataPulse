"""Transactional publication, retries, concurrency control, ordering, constraints and privileges."""

import psycopg
import pytest

from etl.db import ETL_LOCK_KEY, connect
from etl.orchestration.pipeline import load_batch
from tests.conftest import PX_DB, fresh_database, rows, scalar

pytestmark = pytest.mark.integration

FACTS = "SELECT count(*) FROM warehouse.fact_sales"


@pytest.fixture()
def px(fixture_dir):
    """Fresh database per test (these tests deliberately break loads)."""
    fresh_database(PX_DB)
    return fixture_dir


def test_out_of_order_batch_is_refused(px):
    res = load_batch(px / "batch_002", dbname=PX_DB)
    assert res.status == "REJECTED" and "never received" in res.message
    assert scalar(PX_DB, FACTS) == 0


def test_failed_publish_rolls_back_everything_and_failure_is_logged(px):
    res = load_batch(px / "batch_001", dbname=PX_DB, fail_after_step="load_fact_sales")
    assert res.status == "FAILED"
    # nothing published: staging, dimensions and facts were in the same rolled-back transaction
    assert scalar(PX_DB, FACTS) == 0
    assert scalar(PX_DB, "SELECT count(*) FROM staging.order_items") == 0
    assert scalar(PX_DB, "SELECT count(*) FROM warehouse.dim_customer") == 0
    # failure evidence survives (written on a separate autocommit connection)
    run = rows(PX_DB, "SELECT status, error_class, finished_at FROM ops.etl_run WHERE run_id = %s", (res.run_id,))[0]
    assert run["status"] == "FAILED" and run["error_class"] == "InjectedFailure" and run["finished_at"]
    assert scalar(PX_DB, "SELECT status FROM ops.batch_manifest WHERE batch_id = 'fixture-b001'") == "FAILED"
    assert scalar(PX_DB, "SELECT count(*) FROM ops.etl_step_log WHERE run_id = %s AND step_name = 'load_fact_sales'",
                  (res.run_id,)) == 1


def test_retry_after_failure_publishes_exactly_once(px):
    assert load_batch(px / "batch_001", dbname=PX_DB, fail_after_step="stage_orders").status == "FAILED"
    retry = load_batch(px / "batch_001", dbname=PX_DB)
    assert retry.status == "SUCCEEDED"
    assert scalar(PX_DB, FACTS) == 4
    assert scalar(PX_DB, "SELECT count(*) FROM raw.order_items") == 4  # raw ingested once, reused by retry
    assert scalar(PX_DB, "SELECT status FROM ops.batch_manifest WHERE batch_id = 'fixture-b001'") == "PUBLISHED"


def test_concurrent_loader_is_rejected_by_advisory_lock(px):
    with connect("etl", dbname=PX_DB, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (ETL_LOCK_KEY,))
        res = load_batch(px / "batch_001", dbname=PX_DB)
        holder.execute("SELECT pg_advisory_unlock(%s)", (ETL_LOCK_KEY,))
    assert res.status == "REJECTED" and "lock" in res.message
    assert scalar(PX_DB, FACTS) == 0
    assert load_batch(px / "batch_001", dbname=PX_DB).status == "SUCCEEDED"


def test_critical_quality_failure_blocks_publication(px):
    with connect("admin", dbname=PX_DB) as conn:  # a deliberately failing CRITICAL check
        conn.execute("""INSERT INTO ops.dq_check (check_id, check_name, category, severity, description, check_sql)
                        VALUES ('DQ099', 'test_always_fails', 'test', 'CRITICAL', 'test-only check',
                                'SELECT 1::bigint, jsonb_build_object(''batch'', $1::text)')""")
        conn.commit()
    res = load_batch(px / "batch_001", dbname=PX_DB)
    assert res.status == "FAILED" and "DQ099" in res.message
    assert scalar(PX_DB, FACTS) == 0
    assert scalar(PX_DB, "SELECT status FROM ops.dq_result WHERE run_id = %s AND check_id = 'DQ099'",
                  (res.run_id,)) == "FAIL"


def test_materialized_view_refresh_command(px):
    from etl.orchestration.pipeline import refresh_marts
    assert load_batch(px / "batch_001", dbname=PX_DB).status == "SUCCEEDED"
    res = refresh_marts(dbname=PX_DB)
    assert res.status == "SUCCEEDED"
    assert {r["mview_name"] for r in res.quality} == {"marts.mv_monthly_revenue", "marts.mv_product_summary",
                                                      "marts.mv_customer_summary"}


# ------------------------------------------------------------------ constraints (each in a rolled-back txn)
@pytest.fixture()
def loaded(px):
    assert load_batch(px / "batch_001", dbname=PX_DB).status == "SUCCEEDED"
    assert load_batch(px / "batch_002", dbname=PX_DB).status == "SUCCEEDED"
    return PX_DB


def _violates(sql: str, error):
    with connect("admin", dbname=PX_DB) as conn, pytest.raises(error):
        conn.execute(sql)


def test_duplicate_fact_for_same_order_item_is_impossible(loaded):
    _violates("""INSERT INTO warehouse.fact_sales (order_id, order_item_id, customer_key, product_key, region_key,
                 channel_key, order_date_key, order_ts, status_code, quantity, unit_sale_price, discount_amount,
                 unit_cost, gross_sales_amount, net_sales_amount, cogs_amount, gross_profit_amount, source_updated_at,
                 ingested_at, batch_id, first_batch_id)
                 SELECT order_id, order_item_id, customer_key, product_key, region_key, channel_key, order_date_key,
                        order_ts, status_code, quantity, unit_sale_price, discount_amount, unit_cost,
                        gross_sales_amount, net_sales_amount, cogs_amount, gross_profit_amount, source_updated_at,
                        ingested_at, batch_id, first_batch_id
                 FROM warehouse.fact_sales LIMIT 1""", psycopg.errors.UniqueViolation)


def test_check_constraints_reject_non_positive_quantity(loaded):
    _violates("UPDATE warehouse.fact_sales SET quantity = 0 WHERE order_item_id = 'I1'", psycopg.errors.CheckViolation)


def test_scd2_overlapping_versions_are_impossible(loaded):
    _violates("""UPDATE warehouse.dim_customer SET effective_to = effective_to + interval '1 day'
                 WHERE customer_id = 'C1' AND version = 1""", psycopg.errors.ExclusionViolation)


def test_scd2_at_most_one_current_version(loaded):
    _violates("UPDATE warehouse.dim_customer SET is_current = true, effective_to = '9999-12-31' "
              "WHERE customer_id = 'C1' AND version = 1", psycopg.errors.IntegrityError)


def test_reader_role_cannot_see_warehouse_or_raw(loaded):
    for table in ("warehouse.fact_sales", "raw.customers", "staging.customers"):
        with connect("reader", dbname=PX_DB) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SELECT 1 FROM {table} LIMIT 1")  # noqa: S608 - constant table names


def test_reader_sessions_are_read_only(loaded):
    with connect("reader", dbname=PX_DB) as conn, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("CREATE TEMP TABLE t (x int)")


def test_etl_role_cannot_delete_published_facts(loaded):
    with connect("etl", dbname=PX_DB) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("DELETE FROM warehouse.fact_sales")
