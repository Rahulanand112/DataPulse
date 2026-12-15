"""Database connection helpers, SQL file execution and the single-loader lock."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from etl.config import Role, Settings, get_settings

log = logging.getLogger(__name__)

# Application-wide advisory lock key for the single-loader guarantee. Any value works as long
# as every loader uses the same one; derived from the ASCII of "DPULSE".
ETL_LOCK_KEY = 0x445055_4C5345


class ConcurrentLoadError(RuntimeError):
    """Another ETL process currently holds the loader lock."""


def connect(
    role: Role = "etl",
    *,
    dbname: str | None = None,
    autocommit: bool = False,
    settings: Settings | None = None,
) -> psycopg.Connection:
    settings = settings or get_settings()
    conn = psycopg.connect(**settings.conninfo(role, dbname), autocommit=autocommit, row_factory=dict_row)
    log.debug("connected as %s", settings.describe(role, dbname))
    return conn


def execute_sql_file(conn: psycopg.Connection, path: Path) -> None:
    """Execute a (possibly multi-statement) SQL script without bind parameters."""
    sql_text = path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(sql_text.encode("utf-8"))


@contextmanager
def loader_lock(conn: psycopg.Connection, key: int = ETL_LOCK_KEY) -> Iterator[None]:
    """Session-level advisory lock so only one ETL loader runs at a time.

    `pg_try_advisory_lock` never blocks: a second loader fails fast with ConcurrentLoadError.
    The lock is released explicitly, and automatically if the session dies.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_lock(%s) AS acquired", (key,))
        row = cur.fetchone()
    if not row or not row["acquired"]:
        raise ConcurrentLoadError("Another DataPulse ETL run holds the loader lock; aborting.")
    try:
        yield
    finally:
        try:
            if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                conn.rollback()
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (key,))
            conn.commit()
        except psycopg.Error:  # connection already broken -> lock released with the session
            log.warning("could not release loader lock explicitly; it is released with the session")
