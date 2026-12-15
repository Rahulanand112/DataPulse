"""SQL library contract, parameter validation, identifier whitelists, guards and formatting."""

import re
import sys
from pathlib import Path

import pytest

from etl.analytics import bind_params, get_query, list_queries
from etl.config import get_settings
from etl.migrate import MigrationError, _assert_disposable, reset

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dashboard"))
from components.ui import fmt_inr, fmt_inr_compact  # noqa: E402
from queries import data as dash  # noqa: E402

TECHNIQUES = ["JOIN", "LEFT JOIN", "CTE", "RECURSIVE", "correlated subquery", "FILTER", "HAVING", "ROW_NUMBER",
              "RANK", "DENSE_RANK", "LAG", "LEAD", "running", "rolling", "percentile", "NTILE", "ROLLUP",
              "GROUPING SETS"]


def test_library_has_at_least_twenty_documented_queries():
    qs = list_queries()
    assert len(qs) >= 20
    assert len({q.name for q in qs}) == len(qs)
    for q in qs:
        assert q.objective and q.techniques and q.outputs, q.name


def test_library_covers_required_sql_techniques():
    corpus = " ".join(q.techniques + " " + q.sql for q in list_queries()).lower()
    missing = [t for t in TECHNIQUES if t.lower() not in corpus]
    assert not missing, missing


def test_library_queries_only_read_marts():
    for q in list_queries():
        body = re.sub(r"--[^\n]*", "", q.sql).lower()  # ignore comments
        for schema in ("raw.", "staging.", "warehouse.", "ops."):
            assert schema not in body, f"{q.name} reads {schema}"
        for verb in ("insert ", "update ", "delete ", "drop ", "truncate ", "alter "):
            assert verb not in body, f"{q.name} contains {verb}"


def test_parameters_are_typed_and_injection_text_rejected():
    q = get_query("top_customers")
    assert bind_params(q, {"top_n": "5"}) == {"top_n": 5}
    with pytest.raises(ValueError):
        bind_params(q, {"top_n": "5; DROP TABLE warehouse.fact_sales"})
    with pytest.raises(ValueError):
        bind_params(get_query("monthly_growth"), {"start_date": "2025-01-01' OR '1'='1"})


def test_unknown_parameters_are_rejected():
    with pytest.raises(ValueError, match="unknown parameter"):
        bind_params(get_query("top_customers"), {"limit": 5})


def test_dashboard_identifier_whitelists():
    f = {"start": None, "end": None, "regions": [], "channels": [], "departments": []}
    with pytest.raises(ValueError):
        dash.top_customers("recognized_revenue; DROP TABLE x", True, None)
    with pytest.raises(ValueError):
        dash.product_table("1=1", True, None)
    with pytest.raises(ValueError):
        dash.breakdown(f, "region; DROP TABLE x")
    with pytest.raises(ValueError):
        dash.trend(f, "minute")


def test_destructive_operations_require_datapulse_db_and_explicit_flag():
    with pytest.raises(MigrationError):
        _assert_disposable("postgres")
    with pytest.raises(MigrationError):
        _assert_disposable("production")
    _assert_disposable("datapulse_test")
    with pytest.raises(MigrationError, match="destructive"):
        reset("datapulse_test", confirm=False)


def test_settings_never_expose_password_in_description():
    s = get_settings()
    text = s.describe("admin") + s.describe("reader")
    assert s.passwords["admin"] not in text and s.passwords["reader"] not in text


def test_inr_formatting_uses_indian_grouping():
    assert fmt_inr(12345678.9, 2) == "₹1,23,45,678.90"
    assert fmt_inr(999) == "₹999"
    assert fmt_inr(-1500) == "-₹1,500"
    assert fmt_inr_compact(25_000_000) == "₹2.50 Cr"
    assert fmt_inr_compact(350_000) == "₹3.50 L"
