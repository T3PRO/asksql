"""Command line: demo, ask, check, eval, serve."""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from . import demo
from .database import QueryFailed, Table, connect
from .engine import Asker
from .evaluate import evaluate, save
from .guard import Refused, check
from .policy import Policy
from .providers import ProviderError, make_provider


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default="demo.db", help="SQLite file or postgresql:// address")
    common.add_argument("--policy", type=Path, help="JSON file, default: the demo policy")
    common.add_argument("--provider", choices=["ollama", "claude"], default="ollama")
    common.add_argument("--model")
    parser = argparse.ArgumentParser(prog="asksql", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="create demo.db").add_argument(
        "path", type=Path, nargs="?", default=Path("demo.db")
    )
    commands.add_parser("ask", parents=[common]).add_argument("question")
    commands.add_parser("check", parents=[common], help="show what would run").add_argument("sql")
    test = commands.add_parser("eval", parents=[common], help="measure accuracy")
    test.add_argument("questions", type=Path)
    test.add_argument("--report", type=Path)
    commands.add_parser("serve", parents=[common]).add_argument("--port", type=int, default=8002)
    return parser


def _policy(path: Path | None) -> Policy:
    return Policy.model_validate_json(path.read_text("utf-8")) if path else demo.POLICY


def show(table: Table, most: int = 20) -> str:
    rows = [table.columns, *([str(value) for value in row] for row in table.rows[:most])]
    widths = [max(len(row[i]) for row in rows) for i in range(len(table.columns))]
    lines = ["  ".join(cell.ljust(w) for cell, w in zip(row, widths, strict=True)) for row in rows]
    lines.insert(1, "  ".join("-" * w for w in widths))
    if len(table.rows) > most:
        lines.append(f"... {len(table.rows) - most} more rows")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "demo":
            demo.create(args.path)
            print(f"{args.path} is ready")
            return 0
        database, policy = connect(args.db), _policy(args.policy)
        if args.command == "check":
            print(check(args.sql, database.schema(), policy, database.dialect))
            return 0
        asker = Asker(database, make_provider(args.provider, args.model), policy)
        if args.command == "ask":
            answer = asker.ask(args.question)
            if answer.table is None:
                print(answer.message)
                return 1
            print(f"\n{answer.sql}\n\n{show(answer.table)}\n\n{answer.seconds} s")
            return 0
        if args.command == "eval":
            outcomes = evaluate(
                asker,
                args.questions,
                lambda o: print(f"{o.result:16} {o.attempts} {o.id:20} {o.sql[:80]!r}", flush=True),
            )
            print(
                "\n"
                + "\n".join(f"{k}: {v}" for k, v in Counter(o.result for o in outcomes).items())
            )
            if args.report:
                save(args.report, asker.provider.name, outcomes)
            return 0
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(asker), host="127.0.0.1", port=args.port)
        return 0
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    except (QueryFailed, ProviderError, ValueError, OSError) as error:
        print(f"asksql: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
