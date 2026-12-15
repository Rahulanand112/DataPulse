"""SQL migration runner (Flyway-style) and database bootstrap.

* Versioned migrations  sql/migrations/V###__name.sql  - applied once, in order, each in
  its own transaction. Editing an applied file is detected by checksum and refused.
* Repeatable migrations R__NN_name.sql in sql/{transformations,dimensions,facts,quality,marts}
  - functions, views and check catalogue. Applied in filename order, all in ONE
  transaction, whenever any of their checksums changed.
* Login roles are created from environment variables and made members of the NOLOGIN group
  roles that hold all privileges (dp_etl_writer, dp_analytics_reader).

Everything here runs as the admin/migration role.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import sql

from etl.config import SQL_DIR, Settings, get_settings
from etl.db import connect, execute_sql_file

log = logging.getLogger(__name__)

VERSIONED_DIR = SQL_DIR / "migrations"
REPEATABLE_DIRS = ("transformations", "dimensions", "facts", "quality", "marts")
_VERSIONED_RE = re.compile(r"^V(\d{3})__[a-z0-9_]+\.sql$")
_REPEATABLE_RE = re.compile(r"^R__\d{2}_[a-z0-9_]+\.sql$")
MANAGED_SCHEMAS = ("marts", "warehouse", "staging", "raw", "ops")


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class MigrationFile:
    kind: str  # 'V' or 'R'
    name: str
    path: Path

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def discover() -> tuple[list[MigrationFile], list[MigrationFile]]:
    versioned = []
    for p in sorted(VERSIONED_DIR.glob("*.sql")):
        if not _VERSIONED_RE.match(p.name):
            raise MigrationError(f"Bad versioned migration name: {p.name}")
        versioned.append(MigrationFile("V", p.name, p))
    repeatable = []
    for d in REPEATABLE_DIRS:
        for p in (SQL_DIR / d).glob("R__*.sql"):
            if not _REPEATABLE_RE.match(p.name):
                raise MigrationError(f"Bad repeatable migration name: {p.name}")
            repeatable.append(MigrationFile("R", p.name, p))
    repeatable.sort(key=lambda m: m.name)
    names = [m.name for m in repeatable]
    if len(names) != len(set(names)):
        raise MigrationError("Duplicate repeatable migration names")
    return versioned, repeatable


def _ensure_history(conn: psycopg.Connection) -> None:
    conn.execute("CREATE SCHEMA IF NOT EXISTS ops")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ops.schema_migration (
            name        text PRIMARY KEY,
            kind        char(1) NOT NULL CHECK (kind IN ('V', 'R')),
            checksum    char(64) NOT NULL,
            applied_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.commit()


def ensure_login_roles(conn: psycopg.Connection, settings: Settings) -> None:
    """Create/refresh login users and map them to group roles (idempotent)."""
    mapping = {"etl": "dp_etl_writer", "reader": "dp_analytics_reader"}
    for role, group in mapping.items():
        user, password = settings.users[role], settings.passwords[role]
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user,)).fetchone()
        verb = sql.SQL("ALTER") if exists else sql.SQL("CREATE")
        # Utility statements cannot take bind parameters: identifiers and the
        # password literal are quoted by psycopg.sql, never string-formatted.
        conn.execute(
            sql.SQL("{} ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE").format(
                verb, sql.Identifier(user), sql.Literal(password)
            )
        )
        conn.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(group), sql.Identifier(user)))
        conn.execute(
            sql.SQL("GRANT CONNECT, TEMPORARY ON DATABASE {} TO {}").format(
                sql.Identifier(conn.info.dbname), sql.Identifier(user)
            )
        )
        # Bound runaway dashboard queries at the role level as well.
        if role == "reader":
            conn.execute(
                sql.SQL("ALTER ROLE {} SET statement_timeout = {}").format(
                    sql.Identifier(user), sql.Literal(f"{settings.query_timeout_ms}ms")
                )
            )
            conn.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(sql.Identifier(user)))
    conn.commit()


def migrate(dbname: str | None = None, settings: Settings | None = None) -> dict[str, list[str]]:
    settings = settings or get_settings()
    versioned, repeatable = discover()
    applied_v: list[str] = []
    applied_r: list[str] = []
    with connect("admin", dbname=dbname, settings=settings) as conn:
        _ensure_history(conn)
        history = {
            r["name"]: r["checksum"] for r in conn.execute("SELECT name, checksum FROM ops.schema_migration")
        }
        for m in versioned:
            if m.name in history:
                if history[m.name] != m.checksum:
                    raise MigrationError(f"Applied migration {m.name} was modified (checksum mismatch)")
                continue
            log.info("applying %s", m.name)
            execute_sql_file(conn, m.path)
            conn.execute(
                "INSERT INTO ops.schema_migration (name, kind, checksum) VALUES (%s, 'V', %s)", (m.name, m.checksum)
            )
            conn.commit()
            applied_v.append(m.name)

        # login roles must exist before repeatables that GRANT to group roles run
        ensure_login_roles(conn, settings)

        changed = [m for m in repeatable if history.get(m.name) != m.checksum]
        if changed or applied_v:
            for m in repeatable:
                log.info("applying %s", m.name)
                execute_sql_file(conn, m.path)
                conn.execute(
                    """INSERT INTO ops.schema_migration (name, kind, checksum) VALUES (%s, 'R', %s)
                       ON CONFLICT (name) DO UPDATE SET checksum = EXCLUDED.checksum, applied_at = now()""",
                    (m.name, m.checksum),
                )
                applied_r.append(m.name)
            conn.commit()
    return {"versioned": applied_v, "repeatable": applied_r}


def _assert_disposable(dbname: str) -> None:
    if not re.fullmatch(r"datapulse[a-z0-9_]*", dbname):
        raise MigrationError(f"Refusing destructive operation on database '{dbname}' (not a DataPulse database)")


def reset(dbname: str | None = None, settings: Settings | None = None, *, confirm: bool = False) -> None:
    """Drop and recreate every DataPulse schema. Development databases only."""
    settings = settings or get_settings()
    target = dbname or settings.dbname
    _assert_disposable(target)
    if not confirm:
        raise MigrationError("Reset is destructive; pass confirm=True / --yes-destroy-dev-data")
    with connect("admin", dbname=target, settings=settings) as conn:
        for schema in MANAGED_SCHEMAS:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        conn.commit()
    log.warning("dropped all DataPulse schemas in %s", target)
    migrate(target, settings)


def create_database(dbname: str, settings: Settings | None = None, *, drop_existing: bool = False) -> None:
    """Create a DataPulse database (used for the disposable *_test database)."""
    settings = settings or get_settings()
    _assert_disposable(dbname)
    with connect("admin", dbname="postgres", autocommit=True, settings=settings) as conn:
        if drop_existing:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(dbname)))
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)).fetchone()
        if not exists:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
