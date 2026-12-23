import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from asksql import demo
from asksql.database import Database, Postgres, SQLite
from asksql.engine import Asker
from asksql.providers import Proposal

SERVER = os.environ.get("ASKSQL_TEST_DSN", "postgresql://postgres:dev@127.0.0.1:55432/postgres")


@pytest.fixture(scope="session")
def sqlite_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("db") / "demo.db"
    demo.create(path)
    return path


@pytest.fixture(scope="session")
def postgres_dsn() -> Iterator[str]:
    """The demo data in PostgreSQL, as the owner: the worst case for the read-only rules."""
    name = f"asksql_test_{uuid4().hex[:10]}"
    with psycopg.connect(SERVER, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        dsn = make_conninfo(SERVER, dbname=name)
        with psycopg.connect(dsn) as conn:
            conn.execute(demo.DDL.encode())
            for table, rows in demo.rows().items():
                if table == "bike":
                    conn.execute("ALTER TABLE bike ALTER is_electric TYPE smallint")
                with conn.cursor().copy(
                    sql.SQL("COPY {} FROM STDIN").format(sql.Identifier(table))
                ) as copy:
                    for row in rows:
                        copy.write_row(row)
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("ANALYZE")
        yield dsn
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture(scope="session", params=["sqlite", "postgres"])
def database(request: pytest.FixtureRequest) -> Database:
    if request.param == "sqlite":
        return SQLite(request.getfixturevalue("sqlite_path"))
    return Postgres(request.getfixturevalue("postgres_dsn"))


class Scripted:
    """A model that proposes the given queries, one after the other."""

    name = "scripted"

    def __init__(self, *queries: str) -> None:
        self.queries = list(queries)
        self.seen: list[list[dict[str, str]]] = []

    def propose(self, system: str, messages: list[dict[str, str]]) -> Proposal:
        self.seen.append(list(messages))
        query = self.queries.pop(0)
        return Proposal(plan="", sql=query, answerable=bool(query))


@pytest.fixture(scope="session")
def asker(database: Database) -> Asker:
    return Asker(database, Scripted(), demo.POLICY)
