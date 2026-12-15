# Security

DataPulse is a local development and portfolio system. This page describes what is implemented and what would
change in production.

## Database roles (least privilege)

| role | type | used by | privileges |
|---|---|---|---|
| `datapulse_admin` (`DATAPULSE_ADMIN_USER`) | login, owner | `datapulse db init/reset`, tests | owns schemas; runs migrations; creates the roles below |
| `dp_etl_writer` | group (NOLOGIN) | — | raw/staging: SELECT, INSERT, UPDATE, DELETE, TRUNCATE · warehouse: SELECT, INSERT, UPDATE (**no DELETE/TRUNCATE**) · ops: SELECT, INSERT, UPDATE (`ops.dq_check` read-only) · EXECUTE on pipeline functions |
| `datapulse_etl` | login, member of `dp_etl_writer` | ETL CLI | — |
| `dp_analytics_reader` | group (NOLOGIN) | — | USAGE on **marts only**; SELECT on marts views, EXECUTE on marts functions |
| `datapulse_reader` | login, member of `dp_analytics_reader` | dashboard, `datapulse analytics run` | `default_transaction_read_only = on`, `statement_timeout = 8000ms` (configurable) |

Further hardening:
- `REVOKE CREATE ON SCHEMA public FROM PUBLIC`.
- Function EXECUTE is revoked from PUBLIC by default.
- `ops.refresh_marts()` is `SECURITY DEFINER` with a fixed `search_path`, so the ETL role can refresh
  materialized views it does not own without owning them.

The integration tests verify the following:
- the reader cannot select from `warehouse`, `raw` or `staging`;
- reader sessions are read-only;
- the ETL role cannot `DELETE` from `warehouse.fact_sales`.

## Network exposure

- `docker-compose.yml` publishes PostgreSQL as `127.0.0.1:55432:5432` and the dashboard as `127.0.0.1:8501`.
  Nothing listens on `0.0.0.0`.
- Inside its container Streamlit listens on `0.0.0.0:8501` (required for Docker port forwarding), but the host side
  of the mapping is `127.0.0.1` only. Run locally, it is started with `--server.address 127.0.0.1`.
  `.streamlit/config.toml` disables usage statistics.
- The application container runs as an unprivileged user (UID 10001).

## SQL injection defences

- Every value from users or files reaches PostgreSQL as a **bind parameter** (psycopg `%s` / `%(name)s`) or through
  `COPY`.
- Identifiers that cannot be bound use **whitelists** mapped to `psycopg.sql.Identifier`:
  - breakdown dimensions, trend grains and sort columns (`dashboard/queries/data.py`);
  - inside PL/pgSQL, dynamic SQL uses `format('%I', ...)`.
- The SQL library (`etl/analytics.py`):
  - only predefined files from `sql/analytics/` can run;
  - parameters are declared in each file's header and cast to their declared type before binding;
  - unknown parameters are refused, and text is truncated to 200 characters;
  - execution happens as the read-only role inside a `READ ONLY` transaction, with a 5,000-row cap.
- The dashboard has **no free-form SQL input**. The Performance Lab can only run library queries.
- Tests (`tests/unit/test_safety_and_library.py`, `tests/integration/test_generated_dataset.py`) check the following:
  - `' OR '1'='1`-style filter values match nothing;
  - `DROP TABLE` payloads in parameters are inert;
  - unknown sort keys raise `ValueError`;
  - library queries contain no write statements and read only `marts`.

## Secrets and configuration

- All configuration comes from environment variables. A gitignored `.env` is loaded for local runs.
- `.env.example` contains placeholders only (`change_me_*`). The CI workflow uses throwaway passwords for its
  ephemeral service container.
- Credentials are never logged. `Settings.describe()` prints host, port, database and user only, and DSNs are never
  formatted into log messages. A unit test asserts that `describe()` contains no password.
- Destructive operations (`db reset`, `load-all --full-refresh`) need `--yes-destroy-dev-data` and refuse any
  database whose name does not start with `datapulse`.

## Data privacy

All people, emails (`@example.com`), cities, products and suppliers are **synthetic**. The dashboard still shows
only a redacted sample of rejected records (`marts.v_rejected_samples` removes the `full_name` and `email` keys from
the stored original record), because the same page would be used with real data.

## Development versus production

| area | here (development) | production |
|---|---|---|
| secrets | `.env` file on the developer machine | secret manager (Vault, AWS Secrets Manager, Azure Key Vault) injecting env vars at runtime; rotation; no shared passwords |
| DB authentication | password (scram-sha-256) | IAM / certificate auth, separate users per service and per human |
| transport | plain TCP on loopback | TLS (`sslmode=verify-full`) |
| dashboard access | none (loopback only) | reverse proxy with SSO/OIDC, HTTPS, per-user audit |
| row-level access | none | RLS policies (e.g. by region) or per-team marts |
| auditing | `ops.etl_run` for pipeline actions | `pgaudit`, centralised logs, alerting on failed DQ gates |
| backups | none (data is regenerable) | PITR backups, restore tests |
| admin role | container superuser | separate migration role without SUPERUSER; break-glass access only |
