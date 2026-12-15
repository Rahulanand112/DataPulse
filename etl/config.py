"""Environment-driven configuration.

All credentials come from environment variables (optionally loaded from a local, gitignored
`.env`). Nothing in this module ever logs a password or a full connection string.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

# The SQL, benchmark and docs folders live next to the `etl` package in a source checkout. When the
# package is installed non-editably (Docker image), DATAPULSE_HOME points at the project folder instead.
PROJECT_ROOT = Path(os.environ.get("DATAPULSE_HOME") or Path(__file__).resolve().parent.parent)
SQL_DIR = PROJECT_ROOT / "sql"
BENCHMARK_DIR = PROJECT_ROOT / "benchmarks"
DOCS_DIR = PROJECT_ROOT / "docs"

Role = Literal["admin", "etl", "reader"]

# Load .env once; real environment variables always take precedence.
load_dotenv(PROJECT_ROOT / ".env", override=False)


def _env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None or value == "":
        raise RuntimeError(f"Missing required environment variable {name}. Copy .env.example to .env.")
    return value


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    dbname: str
    test_dbname: str
    users: dict[str, str]
    passwords: dict[str, str]
    query_timeout_ms: int
    seed: int
    data_dir: Path

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = Path(os.environ.get("DATAPULSE_DATA_DIR", "data/generated"))
        if not data_dir.is_absolute():
            data_dir = PROJECT_ROOT / data_dir
        return cls(
            host=_env("DATAPULSE_DB_HOST", "127.0.0.1"),
            port=int(_env("DATAPULSE_DB_PORT", "55432")),
            dbname=_env("DATAPULSE_DB_NAME", "datapulse"),
            test_dbname=_env("DATAPULSE_TEST_DB_NAME", "datapulse_test"),
            users={
                "admin": _env("DATAPULSE_ADMIN_USER", "datapulse_admin"),
                "etl": _env("DATAPULSE_ETL_USER", "datapulse_etl"),
                "reader": _env("DATAPULSE_READER_USER", "datapulse_reader"),
            },
            passwords={
                "admin": _env("DATAPULSE_ADMIN_PASSWORD"),
                "etl": _env("DATAPULSE_ETL_PASSWORD"),
                "reader": _env("DATAPULSE_READER_PASSWORD"),
            },
            query_timeout_ms=int(os.environ.get("DATAPULSE_QUERY_TIMEOUT_MS", "8000")),
            seed=int(os.environ.get("DATAPULSE_SEED", "42")),
            data_dir=data_dir,
        )

    def conninfo(self, role: Role = "etl", dbname: str | None = None) -> dict[str, str | int]:
        """Connection keyword arguments for psycopg.connect (never logged)."""
        return {
            "host": self.host,
            "port": self.port,
            "dbname": dbname or self.dbname,
            "user": self.users[role],
            "password": self.passwords[role],
            "application_name": f"datapulse-{role}",
            "connect_timeout": 10,
        }

    def describe(self, role: Role = "etl", dbname: str | None = None) -> str:
        """Safe, credential-free description for logs."""
        return f"{self.users[role]}@{self.host}:{self.port}/{dbname or self.dbname}"


def get_settings() -> Settings:
    return Settings.from_env()
