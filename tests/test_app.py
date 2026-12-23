import json
from pathlib import Path

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from asksql import demo
from asksql.api import create_app
from asksql.cli import main
from asksql.database import Database, Postgres, QueryFailed, SQLite, Table
from asksql.engine import Asker
from asksql.evaluate import evaluate, same_data
from asksql.policy import Policy
from asksql.providers import Ollama, ProviderError

from .conftest import Scripted

QUESTIONS = Path(__file__).parent.parent / "evals" / "questions.jsonl"


def test_refused_query_is_repaired(database: Database) -> None:
    model = Scripted("SELECT email FROM member", "SELECT count(*) AS n FROM member")
    answer = Asker(database, model, demo.POLICY).ask("How many members?")
    assert answer.table == Table(["n"], [(400,)])
    assert [a.problem is None for a in answer.attempts] == [False, True]
    assert "Column 'email'" in model.seen[1][-1]["content"]


def test_gives_up_after_three_attempts(database: Database) -> None:
    model = Scripted(*["DROP TABLE ride"] * 5)
    answer = Asker(database, model, demo.POLICY).ask("Delete it")
    assert answer.table is None
    assert len(model.queries) == 2


def test_long_results_are_cut(database: Database) -> None:
    model = Scripted("SELECT id FROM ride")
    answer = Asker(database, model, demo.POLICY).ask("All rides")
    assert answer.table
    assert len(answer.table.rows) == 200
    assert answer.truncated


def test_model_is_told_only_what_it_may_see(asker: Asker) -> None:
    text = asker.describe()
    assert "plan text [basic | plus | student]" in text
    assert "email" not in text
    assert "staff_salary" not in text
    assert "Hana" not in text


def test_the_database_refuses_writes_even_without_the_guard(database: Database) -> None:
    with pytest.raises(QueryFailed):
        database.run("DELETE FROM ride", Policy())
    assert database.run("SELECT count(*) FROM ride", Policy()).rows == [(6000,)]


def test_expensive_query_is_refused_before_it_runs(postgres_dsn: str) -> None:
    asker = Asker(Postgres(postgres_dsn), Scripted(), Policy(max_cost=1000))
    with pytest.raises(QueryFailed, match="too expensive"):
        asker.query("SELECT count(*) FROM ride a CROSS JOIN ride b")


def test_postgres_that_is_down() -> None:
    with pytest.raises(QueryFailed):
        Postgres("postgresql://nobody@127.0.0.1:1/x").schema()


@pytest.mark.parametrize(
    ("found", "equal"),
    [
        (Table(["n", "name"], [(2, "b"), (1.001, "a")]), True),
        (Table(["name", "n", "extra"], [("a", 1, 9), ("b", 2, 9)]), True),
        (Table(["name", "n"], [("a", 2), ("b", 1)]), False),
        (Table(["name", "n"], [("a", 1)]), False),
        (Table(["name"], [("a",), ("b",)]), False),
    ],
)
def test_comparison_of_results(found: Table, equal: bool) -> None:
    assert same_data(Table(["name", "n"], [("a", 1), ("b", 2)]), found) == equal


def test_every_reference_query_runs(sqlite_path: Path) -> None:
    cases = [json.loads(line) for line in QUESTIONS.read_text().splitlines()]
    wanted = [case["sql"] or "" for case in cases]
    asker = Asker(SQLite(sqlite_path), Scripted(*wanted), demo.POLICY)
    results = [outcome.result for outcome in evaluate(asker, QUESTIONS)]
    assert set(results) == {"correct", "refused"}
    for case in cases:
        if case["sql"]:
            assert asker.query(case["sql"]).rows, case["id"]


def test_api(sqlite_path: Path) -> None:
    model = Scripted("SELECT name FROM station WHERE docks = 40", "")
    client = TestClient(create_app(Asker(SQLite(sqlite_path), model, demo.POLICY)))
    assert client.post("/ask", json={"question": "Biggest?"}).json()["rows"] == [["Town Hall"]]
    assert "cannot answer" in client.post("/ask", json={"question": "Weather?"}).json()["message"]
    assert client.post("/ask", json={"question": " "}).status_code == 422
    assert "asksql" in client.get("/").text
    assert "email" not in client.get("/schema").text


def test_ollama_provider() -> None:
    reply = {"message": {"content": '{"plan": "p", "sql": "SELECT 1", "answerable": true}'}}
    good = Ollama("m", httpx.MockTransport(lambda _: httpx.Response(200, json=reply)))
    assert good.propose("s", [{"role": "user", "content": "q"}]).sql == "SELECT 1"
    bad = Ollama("m", httpx.MockTransport(lambda _: httpx.Response(200, json={})))
    with pytest.raises(ProviderError):
        bad.propose("s", [])


def test_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = str(tmp_path / "demo.db")
    assert main(["demo", path]) == 0
    assert main(["demo", path]) == 2
    assert main(["check", "--db", path, "SELECT * FROM member"]) == 0
    assert "email" not in capsys.readouterr().out
    assert main(["check", "--db", path, "DROP TABLE member"]) == 1
    assert main(["check", "--db", str(tmp_path / "none.db"), "SELECT 1"]) == 2


def test_docs_grants_are_enough(postgres_dsn: str) -> None:
    """The role from the README can read the allowed columns and nothing else."""
    with psycopg.connect(postgres_dsn, autocommit=True) as conn:
        conn.execute("DROP ROLE IF EXISTS asksql_reader")
        conn.execute("CREATE ROLE asksql_reader LOGIN PASSWORD 'reader'")
        conn.execute("GRANT SELECT ON station, bike, ride, repair TO asksql_reader")
        conn.execute("GRANT SELECT (id, name, plan, joined_on) ON member TO asksql_reader")
    try:
        reader = Postgres(
            psycopg.conninfo.make_conninfo(postgres_dsn, user="asksql_reader", password="reader")
        )
        asker = Asker(reader, Scripted(), demo.POLICY)
        assert asker.query("SELECT count(*) FROM member").rows == [(400,)]
        with pytest.raises(QueryFailed, match="permission denied"):
            reader.run("SELECT email FROM member", Policy())
    finally:
        with psycopg.connect(postgres_dsn, autocommit=True) as conn:
            conn.execute("DROP OWNED BY asksql_reader")
            conn.execute("DROP ROLE asksql_reader")
