"""SQL query library loader and safe runner.

Each file in ``sql/analytics/<category>/NN_name.sql`` starts with a metadata header::

    -- name: monthly_growth
    -- title: ...
    -- category: sales
    -- objective: ...
    -- techniques: ...
    -- params: start_date:date=2024-01-01, end_date:date=2026-07-01
    -- outputs: ...

Parameters are typed and converted in Python, then sent as bind parameters (``%(name)s``):
user input is never concatenated into SQL. Queries run as the read-only analytics role inside
a READ ONLY transaction with the role's statement_timeout, and results are capped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from psycopg.rows import tuple_row

from etl.config import SQL_DIR
from etl.db import connect

ANALYTICS_DIR = SQL_DIR / "analytics"
MAX_ROWS = 5000
_HEADER = re.compile(r"^--\s*(\w+):\s*(.*)$")
_CASTS = {
    "date": lambda v: v if isinstance(v, date) else date.fromisoformat(str(v)),
    "timestamptz": lambda v: v if isinstance(v, datetime) else datetime.fromisoformat(str(v)),
    "int": lambda v: int(v),
    "numeric": lambda v: Decimal(str(v)),
    "text": lambda v: str(v)[:200],
}


@dataclass(frozen=True)
class Param:
    name: str
    type: str
    default: str | None

    def convert(self, value: Any) -> Any:
        if value is None or value == "":
            if self.default is None:
                raise ValueError(f"parameter '{self.name}' is required")
            value = self.default
        try:
            return _CASTS[self.type](value)
        except (ValueError, TypeError, ArithmeticError) as exc:
            raise ValueError(f"parameter '{self.name}' must be a valid {self.type}") from exc


@dataclass(frozen=True)
class Query:
    name: str
    title: str
    category: str
    objective: str
    techniques: str
    outputs: str
    notes: str
    path: Path
    sql: str
    params: tuple[Param, ...] = field(default_factory=tuple)

    @property
    def relative_path(self) -> str:
        return self.path.relative_to(SQL_DIR.parent).as_posix()


def _parse_params(spec: str) -> tuple[Param, ...]:
    spec = spec.strip()
    if not spec or spec.startswith("("):
        return ()
    out = []
    for part in spec.split(","):
        m = re.fullmatch(r"\s*(\w+):(\w+)(?:=(\S+))?\s*", part)
        if not m or m.group(2) not in _CASTS:
            raise ValueError(f"bad param spec: {part!r}")
        out.append(Param(m.group(1), m.group(2), m.group(3)))
    return tuple(out)


def parse_query_file(path: Path) -> Query:
    text = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    for line in text.splitlines():
        m = _HEADER.match(line)
        if not m:
            break
        meta[m.group(1)] = m.group(2).strip()
    missing = {"name", "title", "category", "objective", "techniques", "params", "outputs"} - meta.keys()
    if missing:
        raise ValueError(f"{path.name}: missing header fields {sorted(missing)}")
    params = _parse_params(meta["params"])
    used = set(re.findall(r"%\((\w+)\)s", text))
    declared = {p.name for p in params}
    if used != declared:
        raise ValueError(f"{path.name}: placeholders {sorted(used)} do not match declared params {sorted(declared)}")
    return Query(meta["name"], meta["title"], meta["category"], meta["objective"], meta["techniques"],
                 meta["outputs"], meta.get("notes", ""), path, text, params)


@lru_cache(maxsize=1)
def _load_all() -> tuple[Query, ...]:
    queries = tuple(parse_query_file(p) for p in sorted(ANALYTICS_DIR.glob("*/*.sql"), key=lambda p: p.name))
    names = [q.name for q in queries]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise ValueError(f"duplicate query names: {dupes}")
    return queries


def list_queries(category: str | None = None) -> list[Query]:
    return [q for q in _load_all() if category is None or q.category == category]


def get_query(name: str) -> Query:
    for q in _load_all():
        if q.name == name:
            return q
    raise KeyError(f"unknown query '{name}'")


def bind_params(query: Query, values: dict[str, Any] | None) -> dict[str, Any]:
    values = values or {}
    unknown = set(values) - {p.name for p in query.params}
    if unknown:
        raise ValueError(f"unknown parameter(s) for {query.name}: {sorted(unknown)}")
    return {p.name: p.convert(values.get(p.name)) for p in query.params}


def run_query(name: str, values: dict[str, Any] | None = None, *, dbname: str | None = None,
              limit: int = 500, conn=None) -> tuple[list[str], list[tuple]]:
    """Execute a library query as the read-only role. Returns (columns, rows)."""
    query = get_query(name)
    params = bind_params(query, values)
    limit = max(1, min(int(limit), MAX_ROWS))

    def _exec(c):
        with c.cursor(row_factory=tuple_row) as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(query.sql.encode("utf-8") if not params else query.sql, params or None)
            cols = [d.name for d in cur.description]
            rows = cur.fetchmany(limit)
        c.rollback()
        return cols, rows

    if conn is not None:
        return _exec(conn)
    with connect("reader", dbname=dbname) as c:
        return _exec(c)


def explain_query(name: str, values: dict[str, Any] | None = None, *, analyze: bool = True,
                  dbname: str | None = None, conn=None) -> str:
    """EXPLAIN (optionally ANALYZE, BUFFERS) a *library* query. Never accepts free-form SQL."""
    query = get_query(name)
    params = bind_params(query, values)
    options = "ANALYZE, BUFFERS, FORMAT TEXT" if analyze else "FORMAT TEXT"
    statement = f"EXPLAIN ({options}) {query.sql}"

    def _exec(c):
        with c.cursor(row_factory=tuple_row) as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(statement.encode("utf-8") if not params else statement, params or None)
            text = "\n".join(r[0] for r in cur.fetchall())
        c.rollback()
        return text

    if conn is not None:
        return _exec(conn)
    with connect("reader", dbname=dbname) as c:
        return _exec(c)
