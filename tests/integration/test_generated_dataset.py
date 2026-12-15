"""Generated 'small' dataset: quarantine accuracy, integrity, analytics library and dashboard queries."""

import json
import sys
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from etl.analytics import list_queries, run_query
from tests.conftest import rows, scalar

pytestmark = pytest.mark.integration


def test_rejections_match_the_generator_manifest_exactly(gen_db, generated_small):
    expected = json.loads((generated_small[2] / "manifest.json").read_text())["expected_rejections"]
    got = {}
    for r in rows(gen_db, "SELECT source_entity, error_category, count(*) AS n FROM ops.rejected_record "
                          "WHERE batch_id = 'small-b003' GROUP BY 1, 2"):
        got.setdefault(r["source_entity"], {})[r["error_category"]] = r["n"]
    assert got == expected


def test_all_critical_checks_pass_on_rerun(gen_db):
    from etl.orchestration.pipeline import run_quality
    res = run_quality(dbname=gen_db)
    crit = [q for q in res.quality if q["severity"] == "CRITICAL"]
    assert res.status == "SUCCEEDED" and crit and all(q["status"] == "PASS" for q in crit)


def test_no_duplicate_facts_and_one_current_version_per_key(gen_db):
    assert scalar(gen_db, "SELECT count(*) - count(DISTINCT order_item_id) FROM warehouse.fact_sales") == 0
    for dim, key in (("dim_customer", "customer_id"), ("dim_product", "product_id")):
        assert scalar(gen_db, f"SELECT count(*) FROM (SELECT {key} FROM warehouse.{dim} GROUP BY 1 "  # noqa: S608
                              "HAVING count(*) FILTER (WHERE is_current) <> 1) x") == 0


def test_every_fact_points_to_dimension_version_valid_at_order_time(gen_db):
    assert scalar(gen_db, """SELECT count(*) FROM warehouse.fact_sales f
                             JOIN warehouse.dim_customer c USING (customer_key)
                             JOIN warehouse.dim_product p USING (product_key)
                             WHERE NOT (f.order_ts >= c.effective_from AND f.order_ts < c.effective_to)
                                OR NOT (f.order_ts >= p.effective_from AND f.order_ts < p.effective_to)""") == 0


def test_kpi_function_agrees_with_independent_fact_aggregation(gen_db):
    k = rows(gen_db, "SELECT * FROM marts.fn_kpi_summary('2025-01-01', '2025-12-31')", role="reader")[0]
    direct = rows(gen_db, """SELECT sum(f.net_sales_amount) AS rev, count(DISTINCT f.order_id) AS orders
                             FROM warehouse.fact_sales f JOIN warehouse.dim_date d ON d.date_key = f.order_date_key
                             WHERE f.status_code = 'DELIVERED' AND d.full_date BETWEEN '2025-01-01' AND '2025-12-31'""")[0]
    assert k["recognized_revenue"] == direct["rev"] and k["completed_orders"] == direct["orders"]
    assert k["avg_order_value"] == round(direct["rev"] / direct["orders"], 2)


def test_monthly_materialized_view_matches_live_view(gen_db):
    mv = scalar(gen_db, "SELECT sum(recognized_revenue) FROM marts.mv_monthly_revenue", role="reader")
    live = scalar(gen_db, "SELECT sum(recognized_revenue) FROM marts.v_monthly_sales", role="reader")
    assert mv == live and mv > 0


@pytest.mark.parametrize("query", [q.name for q in list_queries()])
def test_every_library_query_runs_as_reader(gen_db, query):
    cols, data = run_query(query, dbname=gen_db, limit=50)
    assert cols and data, f"{query} returned no rows"


def test_library_top_customers_matches_customer_summary(gen_db):
    _, data = run_query("top_customers", {"top_n": 1}, dbname=gen_db)
    best = scalar(gen_db, "SELECT max(recognized_revenue) FROM marts.mv_customer_summary", role="reader")
    assert data[0][5] == best


def test_library_reconciliation_reports_all_matches(gen_db):
    _, data = run_query("source_reconciliation", dbname=gen_db)
    assert data and all(r[-1] == "MATCH" for r in data)


# ------------------------------------------------------------------ dashboard data layer
@pytest.fixture()
def dash(gen_db, monkeypatch):
    monkeypatch.setenv("DATAPULSE_DB_NAME", gen_db)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dashboard"))
    from queries import data
    data._connection.clear()
    data.cached.clear()
    yield data
    data._connection.clear()
    data.cached.clear()


def _f(**kw):
    base = {"start": date(2025, 1, 1), "end": date(2026, 1, 1), "regions": [], "channels": [], "departments": []}
    return {**base, **kw}


def test_dashboard_kpis_use_inclusive_end_and_match_sql(dash, gen_db):
    k = dash.kpis(_f()).iloc[0]
    expected = scalar(gen_db, "SELECT recognized_revenue FROM marts.fn_kpi_summary('2025-01-01', '2025-12-31')",
                      role="reader")
    assert D(str(k.recognized_revenue)) == expected


def test_dashboard_filters_narrow_results(dash):
    all_regions = dash.breakdown(_f(), "region")
    south = dash.breakdown(_f(regions=["South"]), "region")
    assert set(south.dimension_value) == {"South"} and len(all_regions) > 1


def test_dashboard_filter_values_cannot_inject_sql(dash):
    evil = dash.kpis(_f(regions=["South' OR '1'='1"])).iloc[0]
    assert evil.total_orders == 0          # treated as a literal region name, matches nothing
    top = dash.top_customers("Recognized revenue", True, ["Premium'); DROP TABLE marts.x; --"])
    assert top.empty


def test_dashboard_whitelisted_sort_orders_in_sql(dash):
    top = dash.top_customers("Completed orders", True, None, limit=20)
    assert list(top.completed_orders) == sorted(top.completed_orders, reverse=True)
    asc = dash.product_table("Gross margin", False, None, limit=20)
    vals = [v for v in asc.gross_margin_pct if v is not None]
    assert vals == sorted(vals)


def test_dashboard_trend_has_no_period_beyond_selected_range(dash):
    t = dash.trend(_f(), "month")
    assert len(t) == 12 and t.period_start.max() == date(2025, 12, 1)
