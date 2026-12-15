"""End-to-end checks against the hand-verified fixture (see tests/fixtures/handmade.py).

Tests run in file order: batch 1 assertions, then batch 2, then batch 3 (module-scoped database).
"""

from decimal import Decimal as D

import pytest

from etl.orchestration.pipeline import load_batch
from tests.conftest import FX_DB, fresh_database, rows, scalar
from tests.fixtures.handmade import EXPECTED_REJECTIONS_B3, write_batch

pytestmark = pytest.mark.integration

KPI = "SELECT * FROM marts.fn_kpi_summary('2020-01-01', '2030-12-31')"


@pytest.fixture(scope="module")
def fx(fixture_dir):
    fresh_database(FX_DB)
    return {"dir": fixture_dir, "loaded": set()}


def _load(fx, k):
    if k not in fx["loaded"]:
        res = load_batch(fx["dir"] / f"batch_{k:03d}", dbname=FX_DB)
        assert res.status == "SUCCEEDED", res.message
        fx["loaded"].add(k)
        fx[f"res{k}"] = res
    return fx[f"res{k}"]


# ------------------------------------------------------------------ batch 1
def test_b1_raw_ingestion_preserves_source_values_and_lineage(fx):
    _load(fx, 1)
    r = rows(FX_DB, "SELECT order_item_id, unit_price, source_file, source_row_number, batch_id "
                    "FROM raw.order_items ORDER BY source_row_number")
    assert [x["order_item_id"] for x in r] == ["I1", "I2", "I3", "I4"]
    assert r[0]["unit_price"] == "10000.00"            # kept as original text
    assert r[0]["source_file"] == "order_items.csv" and r[0]["source_row_number"] == 2  # physical line; header = 1
    assert {x["batch_id"] for x in r} == {"fixture-b001"}


def test_b1_recognized_revenue_profit_and_aov_match_hand_calculation(fx):
    _load(fx, 1)
    k = rows(FX_DB, KPI)[0]
    assert k["recognized_revenue"] == D("13700.00")
    assert k["gross_profit"] == D("4200.00")
    assert k["avg_order_value"] == D("6850.00")      # 13700 / 2 distinct completed orders
    assert k["gross_margin_pct"] == D("30.66")       # 4200 / 13700


def test_b1_counts_distinct_orders_not_order_items(fx):
    _load(fx, 1)
    k = rows(FX_DB, KPI)[0]
    assert k["total_orders"] == 3 and k["completed_orders"] == 2 and k["cancelled_orders"] == 1
    assert scalar(FX_DB, "SELECT count(*) FROM warehouse.fact_sales") == 4
    assert k["units_sold"] == 6 and k["unique_customers"] == 2


def test_b1_fact_measures_per_line(fx):
    _load(fx, 1)
    f = {r["order_item_id"]: r for r in rows(FX_DB, "SELECT * FROM warehouse.fact_sales")}
    i1 = f["I1"]
    assert (i1["gross_sales_amount"], i1["net_sales_amount"], i1["cogs_amount"], i1["gross_profit_amount"]) == \
        (D("10000.00"), D("9000.00"), D("6000.00"), D("3000.00"))
    assert f["I3"]["net_sales_amount"] == D("2700.00") and f["I3"]["gross_profit_amount"] == D("600.00")


def test_b1_shipping_allocated_once_per_order_and_excluded_from_revenue(fx):
    _load(fx, 1)
    f = {r["order_item_id"]: r["allocated_shipping_amount"]
         for r in rows(FX_DB, "SELECT order_item_id, allocated_shipping_amount FROM warehouse.fact_sales")}
    assert f["I1"] == D("83.33") and f["I2"] == D("16.67")   # 100 split 10000:2000
    assert f["I1"] + f["I2"] == D("100.00")
    assert scalar(FX_DB, "SELECT sum(allocated_shipping_amount) FROM warehouse.fact_sales") == D("150.00")


def test_b1_replay_is_skipped_and_changes_nothing(fx):
    _load(fx, 1)
    before = scalar(FX_DB, "SELECT md5(string_agg(order_item_id || net_sales_amount, ',' ORDER BY order_item_id)) "
                           "FROM warehouse.fact_sales")
    res = load_batch(fx["dir"] / "batch_001", dbname=FX_DB)
    assert res.status == "SKIPPED"
    after = scalar(FX_DB, "SELECT md5(string_agg(order_item_id || net_sales_amount, ',' ORDER BY order_item_id)) "
                          "FROM warehouse.fact_sales")
    assert before == after
    assert scalar(FX_DB, "SELECT count(*) FROM raw.order_items") == 4  # raw not re-ingested


def test_b1_same_batch_id_with_different_content_is_rejected(fx, tmp_path):
    _load(fx, 1)
    from tests.fixtures.handmade import BATCHES
    items = [list(r) for r in BATCHES[1]["order_items"]]
    items[0][3] = "5"  # quantity changed
    res = load_batch(write_batch(tmp_path, 1, {"order_items": items}), dbname=FX_DB)
    assert res.status == "REJECTED" and "different content" in res.message
    assert scalar(FX_DB, "SELECT quantity FROM warehouse.fact_sales WHERE order_item_id = 'I1'") == 1


# ------------------------------------------------------------------ batch 2
def test_b2_scd2_customer_change_closes_old_version(fx):
    _load(fx, 2)
    v = rows(FX_DB, "SELECT version, segment, effective_from, effective_to, is_current FROM warehouse.dim_customer "
                    "WHERE customer_id = 'C1' ORDER BY version")
    assert [(x["version"], x["segment"], x["is_current"]) for x in v] == [(1, "Standard", False), (2, "Premium", True)]
    assert v[0]["effective_to"] == v[1]["effective_from"]              # half-open, contiguous
    assert v[1]["effective_from"].isoformat() == "2025-05-31T18:30:00+00:00"  # 2025-06-01 00:00 IST


def test_b2_scd1_correction_overwrites_without_new_version(fx):
    _load(fx, 2)
    v = rows(FX_DB, "SELECT version, email FROM warehouse.dim_customer WHERE customer_id = 'C2'")
    assert v == [{"version": 1, "email": "ravi.shah@example.com"}]


def test_b2_historical_facts_keep_their_original_dimension_versions(fx):
    _load(fx, 2)
    f = {r["order_item_id"]: r for r in rows(FX_DB, """
        SELECT f.order_item_id, c.version AS cv, c.segment, p.version AS pv, f.unit_cost
        FROM warehouse.fact_sales f JOIN warehouse.dim_customer c USING (customer_key)
        JOIN warehouse.dim_product p USING (product_key)""")}
    assert (f["I1"]["cv"], f["I1"]["segment"], f["I1"]["pv"], f["I1"]["unit_cost"]) == (1, "Standard", 1, D("6000.00"))
    assert (f["I5"]["cv"], f["I5"]["segment"], f["I5"]["pv"], f["I5"]["unit_cost"]) == (2, "Premium", 2, D("6500.00"))


def test_b2_refund_and_new_order_update_revenue(fx):
    _load(fx, 2)
    k = rows(FX_DB, KPI)[0]
    assert k["recognized_revenue"] == D("21500.00") and k["gross_profit"] == D("7600.00")
    assert k["completed_orders"] == 2 and k["refunded_orders"] == 1 and k["avg_order_value"] == D("10750.00")
    assert scalar(FX_DB, "SELECT status_code FROM warehouse.fact_sales WHERE order_item_id = 'I3'") == "REFUNDED"


def test_b2_revenue_attributed_to_segment_at_order_time(fx):
    _load(fx, 2)
    seg = {r["customer_segment_at_order"]: r["rev"] for r in rows(FX_DB, """
        SELECT customer_segment_at_order, sum(net_sales_amount) AS rev FROM marts.v_sales_lines
        WHERE is_recognized GROUP BY 1""", role="reader")}
    assert seg == {"Standard": D("11000.00"), "Premium": D("10500.00")}


def test_b2_product_price_history(fx):
    _load(fx, 2)
    h = rows(FX_DB, "SELECT version, list_price, price_change_pct FROM marts.v_product_price_history "
                    "WHERE product_id = 'P1' ORDER BY version", role="reader")
    assert [(x["version"], x["list_price"]) for x in h] == [(1, D("10000.00")), (2, D("11000.00"))]
    assert h[1]["price_change_pct"] == D("10.00")


def test_b2_materialized_views_refreshed_after_load(fx):
    _load(fx, 2)
    assert scalar(FX_DB, "SELECT recognized_revenue FROM marts.mv_customer_summary WHERE customer_id = 'C1'",
                  role="reader") == D("21500.00")
    runs = scalar(FX_DB, "SELECT count(DISTINCT mview_name) FROM ops.mview_refresh_log WHERE run_id = %s",
                  (fx["res2"].run_id,))
    assert runs == 3


COHORTS = ("SELECT cohort_month::text, cohort_customers, months_since_first, retention_pct "
           "FROM marts.v_customer_cohorts ORDER BY 1, 3")


def test_b2_cohorts_exclude_incomplete_latest_month(fx):
    _load(fx, 2)
    # Data now ends 2025-07-01, so July 2025 is incomplete and must not appear (C1's O4 is in July).
    assert rows(FX_DB, COHORTS, role="reader") == [
        {"cohort_month": "2025-03-01", "cohort_customers": 1, "months_since_first": 0, "retention_pct": D("100.00")}]


# ------------------------------------------------------------------ batch 3
def test_b3_invalid_records_quarantined_with_expected_categories(fx):
    _load(fx, 3)
    got = {}
    for r in rows(FX_DB, "SELECT source_entity, error_category, count(*) AS n FROM ops.rejected_record "
                         "WHERE batch_id = 'fixture-b003' GROUP BY 1, 2"):
        got.setdefault(r["source_entity"], {})[r["error_category"]] = r["n"]
    assert got == EXPECTED_REJECTIONS_B3


def test_b3_rejected_records_keep_original_values_and_reason(fx):
    _load(fx, 3)
    r = rows(FX_DB, "SELECT source_record_id, reason, original_record, batch_id, rejected_at FROM ops.rejected_record "
                    "WHERE error_category = 'MALFORMED_NUMERIC'")[0]
    assert r["source_record_id"] == "I10" and r["original_record"]["unit_price"] == "abc"
    assert r["reason"] and r["batch_id"] == "fixture-b003" and r["rejected_at"] is not None


def test_b3_valid_rows_of_a_dirty_batch_are_still_loaded(fx):
    _load(fx, 3)
    k = rows(FX_DB, KPI)[0]
    assert k["recognized_revenue"] == D("22500.00") and k["gross_profit"] == D("7900.00")
    assert scalar(FX_DB, "SELECT count(*) FROM warehouse.fact_sales WHERE order_item_id = 'I9'") == 1


def test_b3_critical_checks_pass_and_warnings_flag_source_problems(fx):
    res = _load(fx, 3)
    crit = [q for q in res.quality if q["severity"] == "CRITICAL"]
    assert len(crit) >= 15 and all(q["status"] == "PASS" for q in crit)
    warn = {q["check_id"]: q for q in res.quality if q["severity"] == "WARNING"}
    assert warn["DQ101"]["status"] == "FAIL" and warn["DQ101"]["violation_count"] == 6
    stored = scalar(FX_DB, "SELECT count(*) FROM ops.dq_result WHERE run_id = %s", (res.run_id,))
    assert stored == len(res.quality)


def test_b3_cohort_retention_once_month_is_complete(fx):
    _load(fx, 3)
    # Data now reaches 2025-08-01: July is complete (C1 active in month 4); August (C2's first order) is not.
    assert rows(FX_DB, COHORTS, role="reader") == [
        {"cohort_month": "2025-03-01", "cohort_customers": 1, "months_since_first": 0, "retention_pct": D("100.00")},
        {"cohort_month": "2025-03-01", "cohort_customers": 1, "months_since_first": 4, "retention_pct": D("100.00")}]


def test_b3_source_to_warehouse_reconciliation_is_exact(fx):
    _load(fx, 3)
    diffs = rows(FX_DB, "SELECT measure, warehouse_value - source_value AS d FROM marts.v_reconciliation", role="reader")
    assert diffs and all(r["d"] == 0 for r in diffs), diffs


def test_b3_run_statistics_recorded(fx):
    res = _load(fx, 3)
    items = next(s for s in res.entity_stats if s["entity"] == "order_items")
    assert (items["received"], items["valid"], items["rejected"], items["duplicates"]) == (5, 1, 4, 1)
    run = rows(FX_DB, "SELECT status, rows_rejected, duration_ms FROM ops.etl_run WHERE run_id = %s", (res.run_id,))[0]
    assert run["status"] == "SUCCEEDED" and run["rows_rejected"] == 6 and run["duration_ms"] > 0
