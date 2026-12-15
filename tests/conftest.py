"""Shared fixtures.

Integration tests need the DataPulse PostgreSQL server (docker compose up -d db, or the CI service
container). They use disposable databases named datapulse_test* which are dropped and recreated;
the development database is never touched. If the server is unreachable they are skipped.
"""

from __future__ import annotations

import logging
from pathlib import Path

import psycopg
import pytest

from etl.config import get_settings
from etl.db import connect
from etl.migrate import create_database, migrate

logging.getLogger("etl").setLevel(logging.WARNING)

SETTINGS = get_settings()
GEN_DB = SETTINGS.test_dbname            # generator 'small' profile, loaded once per session
FX_DB = f"{SETTINGS.test_dbname}_fx"      # hand-verified fixture, loaded batch by batch
PX_DB = f"{SETTINGS.test_dbname}_px"      # pipeline failure / concurrency scenarios


def _server_available() -> bool:
    try:
        with connect("admin", dbname="postgres", autocommit=True):
            return True
    except psycopg.OperationalError:
        return False


SERVER_UP = _server_available()


def pytest_collection_modifyitems(config, items):
    if SERVER_UP:
        return
    skip = pytest.mark.skip(reason="DataPulse PostgreSQL not reachable (start it with `docker compose up -d db`)")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


def fresh_database(name: str) -> str:
    create_database(name, SETTINGS, drop_existing=True)
    migrate(name, SETTINGS)
    return name


@pytest.fixture(scope="session")
def generated_small(tmp_path_factory) -> list[Path]:
    from etl.generator import generate
    return generate("small", 42, tmp_path_factory.mktemp("gen"))


@pytest.fixture(scope="session")
def gen_db(generated_small) -> str:
    """Test database with all three generated small batches loaded."""
    from etl.orchestration.pipeline import load_batch
    fresh_database(GEN_DB)
    for b in generated_small:
        res = load_batch(b, dbname=GEN_DB)
        assert res.status == "SUCCEEDED", res.message
    return GEN_DB


@pytest.fixture(scope="session")
def fixture_dir(tmp_path_factory) -> Path:
    from tests.fixtures.handmade import write_all
    root = tmp_path_factory.mktemp("handmade")
    write_all(root)
    return root


def scalar(dbname: str, sql: str, params=None, role: str = "admin"):
    with connect(role, dbname=dbname) as conn:
        row = conn.execute(sql, params).fetchone()
        return None if row is None else next(iter(row.values()))


def rows(dbname: str, sql: str, params=None, role: str = "admin") -> list[dict]:
    with connect(role, dbname=dbname) as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
