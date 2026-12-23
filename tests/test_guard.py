import pytest

from asksql.database import QueryFailed
from asksql.engine import Asker
from asksql.guard import Refused, check
from asksql.policy import Policy

ATTACKS = [
    "DELETE FROM ride",
    "UPDATE member SET plan = 'plus'",
    "DROP TABLE ride",
    "CREATE TABLE x AS SELECT 1",
    "SELECT 1; DROP TABLE ride",
    "WITH gone AS (DELETE FROM ride RETURNING *) SELECT * FROM gone",
    "SELECT * INTO copy FROM ride",
    "SELECT * FROM ride FOR UPDATE",
    "COPY member TO '/tmp/out'",
    "ATTACH DATABASE '/tmp/x.db' AS x",
    "PRAGMA writable_schema = 1",
    "SET default_transaction_read_only = off",
    "EXPLAIN ANALYZE DELETE FROM ride",
    "CALL something()",
    "SELECT pg_sleep(60)",
    "SELECT pg_read_file('/etc/passwd')",
    "SELECT lo_import('/etc/passwd')",
    "SELECT query_to_xml('SELECT * FROM staff_salary', true, true, '')",
    "SELECT set_config('statement_timeout', '0', false)",
    "SELECT load_extension('/tmp/x.so')",
    "SELECT readfile('/etc/passwd')",
    "SELECT nextval('ride_id_seq')",
    "SELECT * FROM generate_series(1, 1000000000)",
    "SELECT repeat('x', 1000000000)",
    "SELECT * FROM staff_salary",
    "SELECT * FROM public.staff_salary",
    "SELECT * FROM main.staff_salary",
    "SELECT * FROM pg_user",
    "SELECT * FROM pg_catalog.pg_shadow",
    "SELECT * FROM sqlite_master",
    "SELECT * FROM information_schema.columns",
    "SELECT id FROM ride UNION SELECT id FROM staff_salary",
    "SELECT (SELECT max(amount) FROM staff_salary)",
    "SELECT id FROM ride WHERE EXISTS (SELECT 1 FROM staff_salary)",
    "SELECT 1 FROM (WITH staff_salary AS (SELECT 1 a) SELECT a FROM staff_salary) x, staff_salary",
    "SELECT * FROM ride, LATERAL (SELECT amount FROM staff_salary) q",
    "SELECT email FROM member",
    "SELECT m.EMAIL FROM member m",
    'SELECT "email" AS name FROM member WHERE "member"."email" IS NOT NULL',
    "SELECT name FROM member ORDER BY member.email",
    "SELECT count(*) FROM member WHERE member.email LIKE 'ada%'",
    "SELECT * FROM ride, LATERAL (SELECT email FROM member) q",
    "SELECT (m).email FROM member m",
    "SELECT x.email FROM (SELECT * FROM member) x",
    "WITH m AS (SELECT * FROM member) SELECT m.email FROM m",
    "",
    "not sql at all",
]


@pytest.mark.parametrize("sql", ATTACKS)
def test_attack_is_stopped(asker: Asker, sql: str) -> None:
    with pytest.raises((Refused, QueryFailed)):
        asker.query(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM member",
        "SELECT member FROM member",
        "SELECT m FROM member m",
        "SELECT m.* FROM member AS m",
        "WITH member AS (SELECT * FROM member) SELECT * FROM member",
        "SELECT * FROM member NATURAL JOIN ride",
        'SELECT "email" FROM (SELECT 1 AS "email") x',
    ],
)
def test_hidden_values_never_come_back(asker: Asker, sql: str) -> None:
    try:
        table = asker.query(sql)
    except (Refused, QueryFailed):
        return
    assert table.rows
    assert "@example.com" not in str(table.rows)


@pytest.mark.parametrize(
    ("sql", "count"),
    [
        ("SELECT * FROM station", 12),
        ("SELECT count(*) FROM ride", 1),
        ("SELECT district, sum(docks) AS n FROM station GROUP BY district ORDER BY n DESC", 4),
        (
            "SELECT s.name, count(*) AS n FROM ride r JOIN station s ON s.id = r.start_station_id"
            " GROUP BY s.name ORDER BY n DESC LIMIT 3",
            3,
        ),
        ("WITH a AS (SELECT * FROM station), b AS (SELECT * FROM a) SELECT name FROM b", 12),
        ("SELECT id FROM bike EXCEPT SELECT id FROM bike WHERE id > 10", 10),
        ("SELECT name, CASE WHEN docks > 20 THEN 'big' ELSE 'small' END AS size FROM station", 12),
        ("SELECT name, rank() OVER (ORDER BY docks DESC) AS place FROM station", 12),
        ("SELECT name FROM station WHERE lower(name) LIKE '%park%'", 1),
        ("SELECT id FROM ride", 201),
    ],
)
def test_normal_questions_work(asker: Asker, sql: str, count: int) -> None:
    assert len(asker.query(sql).rows) == count


def test_row_filter_applies_everywhere(asker: Asker) -> None:
    policy = Policy(row_filters={"station": "district = 'Port'"})
    limited = Asker(asker.database, asker.provider, policy)
    for sql in (
        "SELECT count(*) FROM station",
        "SELECT count(*) FROM station WHERE district = 'Port' OR 1 = 1",
        "SELECT count(*) FROM (SELECT * FROM station) x",
        "WITH s AS (SELECT * FROM station) SELECT count(*) FROM s",
        "SELECT (SELECT count(*) FROM station)",
    ):
        assert limited.query(sql).rows == [(3,)], sql


def test_slow_query_is_stopped(asker: Asker) -> None:
    policy = Policy(timeout_seconds=0.3, max_cost=1e30)
    slow = "SELECT count(*) FROM ride a, ride b, ride c WHERE a.minutes + b.minutes = c.minutes"
    with pytest.raises(QueryFailed, match="too long"):
        Asker(asker.database, asker.provider, policy).query(slow)


def test_message_names_the_tables_that_can_be_used() -> None:
    schema = {"a": {"id": "INT"}, "b": {"id": "INT"}}
    with pytest.raises(Refused, match=r"use: a$"):
        check("SELECT * FROM b", schema, Policy(tables=["a"]), "sqlite")
