"""Question to SQL to rows, with a chance to repair a query that was refused or failed."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .database import Database, QueryFailed, Table
from .guard import Refused, check
from .policy import Policy
from .providers import SYSTEM, Provider


@dataclass(frozen=True)
class Attempt:
    sql: str
    problem: str | None


@dataclass(frozen=True)
class Answer:
    question: str
    table: Table | None
    sql: str = ""
    plan: str = ""
    message: str = ""
    truncated: bool = False
    attempts: list[Attempt] = field(default_factory=list)
    seconds: float = 0.0


class Asker:
    def __init__(
        self, database: Database, provider: Provider, policy: Policy, max_attempts: int = 3
    ) -> None:
        self.database = database
        self.provider = provider
        self.policy = policy
        self.max_attempts = max_attempts
        self.schema = database.schema()
        self.system = SYSTEM.format(dialect=database.dialect, schema=self.describe())

    def query(self, sql: str) -> Table:
        """Run SQL from anywhere, with every rule applied."""
        safe = check(sql, self.schema, self.policy, self.database.dialect)
        return self.database.run(safe, self.policy)

    def describe(self) -> str:
        """The visible schema. Short text columns show their values, so filters use real ones."""
        lines = []
        for table, columns in self.schema.items():
            if not self.policy.allows(table):
                continue
            shown = []
            for column, kind in columns.items():
                if self.policy.hides(table, column):
                    continue
                text = f"{column} {kind.lower()}"
                if "char" in kind.lower() or kind.lower() == "text":
                    text += self._values(table, column)
                shown.append(text)
            lines.append(f"{table}({', '.join(shown)})")
        return "\n".join(lines)

    def _values(self, table: str, column: str, most: int = 12) -> str:
        try:
            found = self.query(
                f'SELECT DISTINCT "{column}" FROM "{table}"'
                f' WHERE "{column}" IS NOT NULL LIMIT {most + 1}'
            ).rows
        except (Refused, QueryFailed):
            return ""
        values = sorted(str(row[0]) for row in found)
        if not values or len(values) > most or max(map(len, values)) > 30:
            return ""
        return " [" + " | ".join(values) + "]"

    def ask(self, question: str) -> Answer:
        started = time.perf_counter()
        messages = [{"role": "user", "content": question}]
        attempts: list[Attempt] = []
        while len(attempts) < self.max_attempts:
            proposal = self.provider.propose(self.system, messages)
            if not proposal.answerable or not proposal.sql.strip():
                message = "This database cannot answer that question."
                return Answer(
                    question, None, "", proposal.plan, message, False, attempts, _since(started)
                )
            try:
                table = self.query(proposal.sql)
            except (Refused, QueryFailed) as error:
                attempts.append(Attempt(proposal.sql, str(error)))
                messages += [
                    {"role": "assistant", "content": proposal.model_dump_json()},
                    {"role": "user", "content": f"That query was not run: {error}. Correct it."},
                ]
                continue
            attempts.append(Attempt(proposal.sql, None))
            rows = table.rows[: self.policy.max_rows]
            return Answer(
                question,
                Table(table.columns, rows),
                proposal.sql,
                proposal.plan,
                truncated=len(table.rows) > len(rows),
                attempts=attempts,
                seconds=_since(started),
            )
        message = f"No safe query was found: {attempts[-1].problem}."
        return Answer(question, None, "", "", message, False, attempts, _since(started))


def _since(started: float) -> float:
    return round(time.perf_counter() - started, 2)
