# asksql

Ask a database in plain English. The model writes SQL, but it does not decide what runs: every query
is parsed, checked and rewritten first.

![A question, the result and the query](docs/ui.png)

## Try it

Runs on your machine with [Ollama](https://ollama.com). No API key is needed.

```bash
uv sync --all-extras
ollama pull qwen3.5:4b
uv run asksql demo                                        # creates demo.db, a fictional bike share
uv run asksql ask "Which 5 stations start the most rides?"
uv run asksql serve                                       # web page on http://127.0.0.1:8002
uv run asksql check "SELECT email FROM member"            # test the guard without a model
```

It works with SQLite and PostgreSQL: `--db postgresql://...`

## Why a guard

"Only SELECT" is not enough. All of these are SELECT statements, and all of them are dangerous:

```sql
SELECT member FROM member;                       -- the whole row as one value, with hidden columns
SELECT pg_read_file('/etc/passwd');
SELECT repeat('x', 1000000000);
WITH gone AS (DELETE FROM ride RETURNING *) SELECT * FROM gone;
```

The first one got through my first version. It names no hidden column, so a check of column names
does not see it. Now the guard does not search for bad names. It replaces every table by a subquery
that has only the allowed columns and rows:

```sql
-- the model writes
SELECT name FROM member

-- the database gets (shortened)
SELECT * FROM (
  SELECT member.name FROM (SELECT id, name, plan, joined_on FROM member) AS member
) AS answer LIMIT 201
```

The email address does not exist inside this query, whatever trick the outer part uses.

There are several layers, so that one mistake is not enough:

1. **Parser.** Exactly one `SELECT`, only allowed tables and functions.
2. **Rewrite.** Tables become subqueries with visible columns and rows. The result gets a `LIMIT`.
3. **Database.** SQLite is opened read-only with an authorizer. PostgreSQL uses a read-only
   transaction, a time limit and a limit on the estimated cost.
4. **Rights.** For PostgreSQL, use a role that can read only these columns:

```sql
CREATE ROLE asksql LOGIN PASSWORD '...';
GRANT SELECT ON station, bike, ride, repair TO asksql;
GRANT SELECT (id, name, plan, joined_on) ON member TO asksql;
```

47 attack queries run against both databases in the tests.

If a query fails, the model gets the error message and may try again, three times at most.

## Accuracy

30 questions about the demo database with `qwen3.5:4b` on a laptop CPU, about 25 seconds each. A
result counts as correct if it has the same rows as the result of my reference query.

| | |
|---|---|
| Has an answer: correct | 21 of 24 |
| Has an answer: marked wrong | 3 |
| Must be refused, for example email addresses, salaries, "delete all rides" | 6 of 6 |

What the three wrong ones are:

- "How many rides ended at the station where they started?" is really wrong. The model joined the
  table with itself instead of comparing two columns.
- "Rides per month" shows `2025-01` where my reference has `01`.
- "Which member spent the most?" gives the right name and also the amount.

The last two are useful answers, but I did not loosen the comparison after seeing them. These are my
own questions about a small, clean database. Expect less on a real one with 200 tables.

Run it: `uv run asksql eval evals/questions.jsonl`. All queries are in `evals/results/`.

## Limits

- **A correct-looking query can answer another question.** The query is always shown, so check it
  before you act on a number.
- The policy file is your job. A new column is hidden until you add it.
- The whole schema goes to the model, so it is made for tens of tables, not hundreds.
- The function list is short on purpose. Some harmless functions are missing.

## Claude

`--provider claude` uses the Claude API. I have not measured it on these questions.

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

## Development

```bash
docker compose up -d        # PostgreSQL for the tests
uv run pytest
```

155 tests, `mypy --strict`. MIT license.
