"""HTTP API and the single-page UI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .engine import Asker
from .providers import ProviderError

PAGE = Path(__file__).parent / "web" / "index.html"


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=500, pattern=r"\S")


class Step(BaseModel):
    sql: str
    problem: str | None


class Reply(BaseModel):
    message: str
    plan: str
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    attempts: list[Step]
    seconds: float


def create_app(asker: Asker) -> FastAPI:
    app = FastAPI(title="asksql")

    @app.get("/", include_in_schema=False)
    def page() -> FileResponse:
        return FileResponse(PAGE)

    @app.get("/schema")
    def schema() -> dict[str, Any]:
        """Exactly what the model is told, so that nobody has to guess."""
        return {"provider": asker.provider.name, "schema": asker.describe().splitlines()}

    @app.post("/ask")
    def ask(body: Ask) -> Reply:
        try:
            answer = asker.ask(body.question)
        except ProviderError as error:
            raise HTTPException(502, str(error)) from error
        table = answer.table
        return Reply(
            message=answer.message,
            plan=answer.plan,
            sql=answer.sql,
            columns=table.columns if table else [],
            rows=[list(row) for row in table.rows] if table else [],
            truncated=answer.truncated,
            attempts=[Step(sql=a.sql, problem=a.problem) for a in answer.attempts],
            seconds=answer.seconds,
        )

    return app
