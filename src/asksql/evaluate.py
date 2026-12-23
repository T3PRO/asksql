"""Execution accuracy: does the generated query return the same data as the reference query?"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from itertools import permutations
from pathlib import Path
from typing import Any

from .database import Table
from .engine import Asker
from .providers import ProviderError


def _value(value: Any) -> Any:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return str(value)


def same_data(expected: Table, found: Table) -> bool:
    """Ignore row order, column names and up to two extra columns. Values must be equal."""
    width, given = len(expected.columns), len(found.columns)
    if len(expected.rows) != len(found.rows) or not width <= given <= width + 2 or given > 7:
        return False
    wanted = Counter(tuple(map(_value, row)) for row in expected.rows)
    rows = [tuple(map(_value, row)) for row in found.rows]
    return any(
        Counter(tuple(row[i] for i in order) for row in rows) == wanted
        for order in permutations(range(given), width)
    )


@dataclass(frozen=True)
class Outcome:
    id: str
    question: str
    result: str
    sql: str
    attempts: int
    problems: list[str]
    seconds: float


def evaluate(
    asker: Asker, path: Path, progress: Callable[[Outcome], None] = lambda _: None
) -> list[Outcome]:
    outcomes = []
    for line in path.read_text("utf-8").splitlines():
        case = json.loads(line)
        try:
            answer = asker.ask(case["question"])
        except ProviderError as error:
            outcome = Outcome(case["id"], case["question"], "error", "", 0, [str(error)], 0)
        else:
            if case.get("sql") is None:
                result = "refused" if answer.table is None else "answered anyway"
            elif answer.table is None:
                result = "no answer"
            else:
                same = same_data(asker.query(case["sql"]), answer.table)
                result = "correct" if same else "wrong"
            problems = [a.problem for a in answer.attempts if a.problem]
            outcome = Outcome(
                case["id"],
                case["question"],
                result,
                answer.sql,
                len(answer.attempts),
                problems,
                answer.seconds,
            )
        outcomes.append(outcome)
        progress(outcome)
    return outcomes


def save(path: Path, model: str, outcomes: list[Outcome]) -> None:
    totals = Counter(o.result for o in outcomes)
    report = {"model": model, "totals": totals, "outcomes": [asdict(o) for o in outcomes]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", "utf-8")
