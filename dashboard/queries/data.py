"""Dashboard data access — read-only role, marts schema only.

Rules enforced here:
* every query targets ``marts.*`` objects (the dashboard never reads raw/staging/warehouse);
* user-controlled values are bind parameters; identifiers (sort column, breakdown dimension,
  trend grain) are chosen from whitelists and quoted with psycopg.sql;
* results are capped (LIMIT) and cached for a short TTL — the freshness timestamp is shown on pages.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import psycopg
import streamlit as st
from psycopg import sql

from etl.config import BENCHMARK_DIR, get_settings

CACHE_TTL = 300
MAX_ROWS = 2000

BREAKDOWN_DIMENSIONS = {  # label -> value accepted by marts.fn_sales_breakdown (whitelisted there too)
    "Region": "region", "State": "state", "Channel": "channel", "Channel category": "channel_category",
    "Department": "department", "Category": "category", "Customer segment (at order)": "segment",
    "Supplier": "supplier",
}
TREND_GRAINS = {"Daily": "day", "Weekly": "week", "Monthly": "month", "Quarterly": "quarter"}
CUSTOMER_SORT = {  # label -> column of marts.mv_customer_summary
    "Recognized revenue": "recognized_revenue", "Completed orders": "completed_orders",
    "Gross profit": "gross_profit", "Average order value": "avg_order_value", "Last order": "last_order_date",
}
PRODUCT_SORT = {
    "Recognized revenue": "recognized_revenue", "Gross profit": "gross_profit", "Units sold": "units_sold",
    "Gross margin": "gross_margin_pct", "Discount rate": "discount_pct",
}


class DataUnavailable(RuntimeError):
    pass


@st.cache_resource(show_spinner=False)
def _connection() -> psycopg.Connection:
    settings = get_settings()
    params = {**settings.conninfo("reader"), "application_name": "datapulse-dashboard"}
    return psycopg.connect(**params, autocommit=True)


def _conn() -> psycopg.Connection:
    conn = _connection()
    if conn.closed or conn.broken:
        _connection.clear()
        conn = _connection()
    return conn


def query(statement: str | sql.Composable, params: dict | None = None, limit: int = MAX_ROWS) -> pd.DataFrame:
    try:
        conn = _conn()
        with conn.cursor() as cur:
            cur.execute(statement, params or None)
            cols = [d.name for d in cur.description]
            rows = cur.fetchmany(limit)
    except psycopg.OperationalError as exc:
        _connection.clear()
        raise DataUnavailable("Cannot reach the DataPulse database (is `docker compose up -d db` running?)") from exc
    except psycopg.errors.UndefinedTable as exc:
        raise DataUnavailable("DataPulse schemas are missing — run `datapulse db init`.") from exc
    return pd.DataFrame(rows, columns=cols)


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached(statement: str, params: dict | None = None, limit: int = MAX_ROWS) -> pd.DataFrame:
    return query(statement, params, limit)


def _filters(f: dict) -> dict:
    """e = exclusive end (for `< e` predicates); ei = inclusive end (marts.fn_* functions use BETWEEN)."""
    return {"s": f["start"], "e": f["end"], "ei": f["end"] - timedelta(days=1), "r": f["regions"] or None,
            "c": f["channels"] or None, "d": f["departments"] or None}


# ------------------------------------------------------------------ filter options / meta
def date_bounds() -> tuple[date, date]:
    df = cached("SELECT min(order_date) AS lo, max(order_date) AS hi FROM marts.v_daily_sales")
    if df.empty or df.loc[0, "lo"] is None:
        raise DataUnavailable("The warehouse is empty.")
    return df.loc[0, "lo"], df.loc[0, "hi"]


def filter_options() -> dict[str, list[str]]:
    regions = cached("SELECT DISTINCT region_name FROM marts.v_regional_performance ORDER BY 1")
    channels = cached("SELECT DISTINCT channel_name FROM marts.mv_monthly_revenue ORDER BY 1")
    depts = cached("SELECT DISTINCT department_name FROM marts.v_category_performance ORDER BY 1")
    return {"regions": regions.iloc[:, 0].tolist(), "channels": channels.iloc[:, 0].tolist(),
            "departments": depts.iloc[:, 0].tolist()}


def freshness() -> pd.DataFrame:
    return cached("SELECT * FROM marts.v_data_freshness")


# ------------------------------------------------------------------ executive & sales
def kpis(f: dict) -> pd.DataFrame:
    return cached("SELECT * FROM marts.fn_kpi_summary(%(s)s, %(ei)s, %(r)s, %(c)s, %(d)s)", _filters(f))


def trend(f: dict, grain: str) -> pd.DataFrame:
    if grain not in TREND_GRAINS.values():
        raise ValueError("unsupported grain")
    return cached("SELECT * FROM marts.fn_sales_trend(%(s)s, %(ei)s, %(g)s, %(r)s, %(c)s, %(d)s)",
                  {**_filters(f), "g": grain})


def breakdown(f: dict, dimension: str) -> pd.DataFrame:
    if dimension not in BREAKDOWN_DIMENSIONS.values():
        raise ValueError("unsupported dimension")
    return cached("SELECT * FROM marts.fn_sales_breakdown(%(s)s, %(ei)s, %(dim)s, %(r)s, %(c)s, %(d)s)",
                  {**_filters(f), "dim": dimension})


def monthly_by_channel(f: dict) -> pd.DataFrame:
    return cached(
        """SELECT month_start, channel_name, sum(recognized_revenue) AS recognized_revenue,
                  sum(completed_orders) AS completed_orders
           FROM marts.mv_monthly_revenue
           WHERE month_start >= date_trunc('month', %(s)s::date) AND month_start < %(e)s
             AND (%(r)s::text[] IS NULL OR region_name = ANY(%(r)s))
             AND (%(c)s::text[] IS NULL OR channel_name = ANY(%(c)s))
           GROUP BY 1, 2 ORDER BY 1, 2""", _filters(f))


def seasonality() -> pd.DataFrame:
    return cached("SELECT * FROM marts.v_seasonality ORDER BY month_no")


def weekday_pattern(f: dict) -> pd.DataFrame:
    """Average recognized revenue per calendar day, by weekday (gap-filled days count as zero)."""
    return cached(
        """SELECT extract(isodow FROM order_date)::int AS day_of_week, day_name, is_weekend,
                  count(*) AS days_observed, round(avg(recognized_revenue), 2) AS avg_daily_revenue
           FROM marts.v_daily_sales
           WHERE order_date >= %(s)s AND order_date < %(e)s
           GROUP BY 1, 2, 3 ORDER BY 1""", _filters(f))


def monthly_growth() -> pd.DataFrame:
    return cached("SELECT * FROM marts.v_monthly_sales ORDER BY month_start")


# ------------------------------------------------------------------ customers
def segment_mix() -> pd.DataFrame:
    return cached(
        """SELECT current_segment, count(*) AS customers,
                  count(*) FILTER (WHERE completed_orders > 0) AS purchasing_customers,
                  count(*) FILTER (WHERE completed_orders >= 2) AS repeat_customers,
                  sum(recognized_revenue) AS recognized_revenue
           FROM marts.mv_customer_summary GROUP BY 1 ORDER BY 1""")


def repeat_rate() -> pd.DataFrame:
    return cached(
        """SELECT count(*) FILTER (WHERE completed_orders >= 1) AS purchasing,
                  count(*) FILTER (WHERE completed_orders >= 2) AS repeaters,
                  round(100.0 * count(*) FILTER (WHERE completed_orders >= 2)
                        / nullif(count(*) FILTER (WHERE completed_orders >= 1), 0), 2) AS repeat_rate_pct,
                  round(avg(completed_orders) FILTER (WHERE completed_orders >= 1), 2) AS avg_orders
           FROM marts.mv_customer_summary""")


def top_customers(sort_label: str, descending: bool, segments: list[str] | None, limit: int = 500) -> pd.DataFrame:
    column = CUSTOMER_SORT.get(sort_label)
    if column is None:
        raise ValueError("unsupported sort column")
    stmt = sql.SQL(
        """SELECT customer_id, current_segment, city, region_name, completed_orders, recognized_revenue,
                  gross_profit, avg_order_value, first_order_date, last_order_date, segment_versions
           FROM marts.mv_customer_summary
           WHERE completed_orders > 0 AND (%(seg)s::text[] IS NULL OR current_segment = ANY(%(seg)s))
           ORDER BY {col} {dir} NULLS LAST, customer_id
           LIMIT %(lim)s""").format(col=sql.Identifier(column), dir=sql.SQL("DESC" if descending else "ASC"))
    return query(stmt, {"seg": segments or None, "lim": min(int(limit), MAX_ROWS)})


def cohorts(max_offset: int = 12) -> pd.DataFrame:
    return cached("SELECT * FROM marts.v_customer_cohorts WHERE months_since_first <= %(m)s ORDER BY 1, 4",
                  {"m": max_offset})


def rfm_summary() -> pd.DataFrame:
    return cached(
        """SELECT rfm_segment, count(*) AS customers, round(avg(recency_days), 1) AS avg_recency_days,
                  round(avg(frequency), 2) AS avg_frequency, sum(monetary) AS revenue
           FROM marts.v_rfm_segments GROUP BY 1 ORDER BY revenue DESC""")


def segment_transitions() -> pd.DataFrame:
    return cached("SELECT * FROM marts.v_segment_transitions ORDER BY transitions DESC")


def customer_history(customer_id: str) -> pd.DataFrame:
    return query("SELECT * FROM marts.v_customer_history WHERE customer_id = %(id)s ORDER BY version",
                 {"id": customer_id.strip().upper()[:20]})


def customers_with_history(limit: int = 200) -> list[str]:
    df = cached("""SELECT customer_id FROM marts.v_customer_history GROUP BY 1 HAVING count(*) > 1
                   ORDER BY 1 LIMIT %(l)s""", {"l": limit})
    return df["customer_id"].tolist() if not df.empty else []


# ------------------------------------------------------------------ products
def product_table(sort_label: str, descending: bool, departments: list[str] | None, limit: int = 500) -> pd.DataFrame:
    column = PRODUCT_SORT.get(sort_label)
    if column is None:
        raise ValueError("unsupported sort column")
    stmt = sql.SQL(
        """SELECT product_id, product_name, department_name, category_name, supplier_name, current_list_price,
                  units_sold, recognized_revenue, gross_profit, gross_margin_pct, discount_pct, price_versions,
                  revenue_rank
           FROM marts.mv_product_summary
           WHERE (%(d)s::text[] IS NULL OR department_name = ANY(%(d)s))
           ORDER BY {col} {dir} NULLS LAST, product_id
           LIMIT %(lim)s""").format(col=sql.Identifier(column), dir=sql.SQL("DESC" if descending else "ASC"))
    return query(stmt, {"d": departments or None, "lim": min(int(limit), MAX_ROWS)})


def category_performance() -> pd.DataFrame:
    return cached("SELECT * FROM marts.v_category_performance ORDER BY recognized_revenue DESC")


def supplier_performance() -> pd.DataFrame:
    return cached("SELECT * FROM marts.v_supplier_performance ORDER BY revenue_rank")


def discount_bands() -> pd.DataFrame:
    return cached("SELECT * FROM marts.v_discount_bands ORDER BY band_order")


def products_with_price_history() -> pd.DataFrame:
    return cached("""SELECT product_id, max(product_name) AS product_name, count(*) AS versions
                     FROM marts.v_product_price_history GROUP BY 1 HAVING count(*) > 1 ORDER BY 1""")


def price_history(product_id: str) -> pd.DataFrame:
    return query("SELECT * FROM marts.v_product_price_history WHERE product_id = %(p)s ORDER BY version",
                 {"p": product_id[:20]})


# ------------------------------------------------------------------ operations & quality
def batches() -> pd.DataFrame:
    return query("SELECT * FROM marts.v_batches ORDER BY sequence_no, batch_id")


def etl_runs(limit: int = 200) -> pd.DataFrame:
    return query("SELECT * FROM marts.v_etl_runs ORDER BY run_id DESC LIMIT %(l)s", {"l": limit})


def run_steps(run_id: int) -> pd.DataFrame:
    return query("""SELECT step_name, status, duration_ms, rows_affected, started_at
                    FROM marts.v_etl_steps WHERE run_id = %(r)s ORDER BY started_at""", {"r": int(run_id)})


def entity_stats(run_id: int) -> pd.DataFrame:
    return query("""SELECT entity, received, valid, rejected, duplicates, inserted, updated, unchanged
                    FROM marts.v_batch_entity_stats WHERE run_id = %(r)s ORDER BY entity""", {"r": int(run_id)})


def pipeline_health() -> pd.DataFrame:
    return query("SELECT * FROM marts.v_pipeline_health")


def mview_freshness() -> pd.DataFrame:
    return query("""SELECT DISTINCT ON (mview_name) mview_name, refreshed_at, duration_ms, row_count, batch_id
                    FROM marts.v_mview_freshness ORDER BY mview_name, refreshed_at DESC""")


def dq_latest() -> pd.DataFrame:
    return query("""SELECT check_id, check_name, category, severity, status, violation_count, batch_id,
                           executed_at, description, diagnostics
                    FROM marts.v_dq_latest ORDER BY severity, check_id""")


def dq_trend() -> pd.DataFrame:
    return query("""SELECT run_id, batch_id, min(executed_at) AS executed_at,
                           count(*) FILTER (WHERE status = 'PASS') AS passed,
                           count(*) FILTER (WHERE status = 'FAIL' AND severity = 'WARNING') AS warnings,
                           count(*) FILTER (WHERE status = 'FAIL' AND severity = 'CRITICAL') AS critical_failures
                    FROM marts.v_dq_results GROUP BY run_id, batch_id ORDER BY run_id""")


def rejected_summary() -> pd.DataFrame:
    return query("SELECT * FROM marts.v_rejected_summary ORDER BY batch_id, rejected_records DESC")


def rejected_samples(category: str | None, limit: int = 500) -> pd.DataFrame:
    return query("""SELECT batch_id, source_entity, source_record_id, source_row_number, error_category, reason,
                           original_record_redacted, rejected_at
                    FROM marts.v_rejected_samples
                    WHERE (%(c)s::text IS NULL OR error_category = %(c)s)
                    ORDER BY rejected_id LIMIT %(l)s""", {"c": category, "l": limit})


def reconciliation() -> pd.DataFrame:
    return query("""SELECT measure, source_value, warehouse_value, warehouse_value - source_value AS difference
                    FROM marts.v_reconciliation""")


def row_counts() -> pd.DataFrame:
    return query("SELECT * FROM marts.v_warehouse_row_counts")


def storage() -> pd.DataFrame:
    return query("SELECT * FROM marts.v_storage_inventory ORDER BY total_bytes DESC LIMIT 40")


# ------------------------------------------------------------------ benchmarks (saved files, not live)
def benchmark_results() -> dict | None:
    path = Path(BENCHMARK_DIR) / "results" / "benchmark_results.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def default_range(lo: date, hi: date) -> tuple[date, date]:
    """Last 12 full months ending at the latest data date (end exclusive = hi + 1 day)."""
    end = hi + timedelta(days=1)
    start = date(end.year - 1, end.month, 1)
    return max(lo, start), end
