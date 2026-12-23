"""Read-only access. These limits hold even if the guard has a bug."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .guard import Schema
from .policy import Policy


class QueryFailed(RuntimeError):
    """The database refused or stopped the query."""


@dataclass(frozen=True)
class Table:
    columns: list[str]
    rows: list[tuple[Any, ...]]


class Database(Protocol):
    dialect: str

    def schema(self) -> Schema: ...

    def run(self, sql: str, policy: Policy) -> Table: ...


class SQLite:
    dialect = "sqlite"

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        if not self.path.is_file():
            raise QueryFailed(f"{path} does not exist")

    def _open(self) -> sqlite3.Connection:
        return sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)

    def schema(self) -> Schema:
        conn = self._open()
        try:
            names = conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
                " AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            return {
                name: dict(conn.execute("SELECT name, type FROM pragma_table_info(?)", (name,)))
                for (name,) in names
            }
        finally:
            conn.close()

    def run(self, sql: str, policy: Policy) -> Table:
        allowed = {
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_READ,
            sqlite3.SQLITE_FUNCTION,
            sqlite3.SQLITE_RECURSIVE,
        }
        end = time.monotonic() + policy.timeout_seconds
        conn = self._open()
        try:
            conn.set_authorizer(
                lambda action, *_: sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY
            )
            conn.set_progress_handler(lambda: int(time.monotonic() > end), 10_000)
            cursor = conn.execute(sql)
            rows = cursor.fetchmany(policy.max_rows + 1)
            return Table([column[0] for column in cursor.description or []], rows)
        except sqlite3.Error as error:
            late = time.monotonic() > end
            raise QueryFailed("the query took too long" if late else str(error)) from error
        finally:
            conn.close()


class Postgres:
    """Connect as a role that has only SELECT rights. See the README for the grants."""

    dialect = "postgres"

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    def _fetch(self, sql: str, values: Sequence[Any], timeout: float, limit: int) -> Table:
        import psycopg

        options = (
            "-c default_transaction_read_only=on -c search_path=public"
            f" -c statement_timeout={int(timeout * 1000)}"
        )
        try:
            with psycopg.connect(self.dsn, options=options) as conn:
                cursor = conn.execute(sql.encode(), values or None)
                rows = cursor.fetchmany(limit)
                return Table([column.name for column in cursor.description or []], rows)
        except psycopg.errors.QueryCanceled as error:
            raise QueryFailed("the query took too long") from error
        except psycopg.Error as error:
            raise QueryFailed(str(error).splitlines()[0] if str(error) else "no detail") from error

    def schema(self) -> Schema:
        found: Schema = {}
        rows = self._fetch(
            "SELECT table_name, column_name, data_type FROM information_schema.columns"
            " WHERE table_schema = 'public' ORDER BY table_name, ordinal_position",
            (),
            10,
            100_000,
        ).rows
        for table, column, kind in rows:
            found.setdefault(table, {})[column] = kind
        return found

    def run(self, sql: str, policy: Policy) -> Table:
        plan = self._fetch(f"EXPLAIN (FORMAT JSON) {sql}", (), policy.timeout_seconds, 1)
        cost = float(plan.rows[0][0][0]["Plan"]["Total Cost"])
        if cost > policy.max_cost:
            raise QueryFailed(
                f"the query is too expensive (cost {cost:,.0f},"
                f" the limit is {policy.max_cost:,.0f}): filter or group the data more"
            )
        return self._fetch(sql, (), policy.timeout_seconds, policy.max_rows + 1)


def connect(url: str) -> Database:
    if url.startswith(("postgresql://", "postgres://")):
        return Postgres(url)
    return SQLite(url.removeprefix("sqlite:///"))
