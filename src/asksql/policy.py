"""What a question may see. This is code and configuration, never part of the prompt."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tables: list[str] | None = Field(default=None, description="Allowed tables. None means all.")
    hidden_columns: list[str] = Field(default_factory=list, description="table.column")
    row_filters: dict[str, str] = Field(
        default_factory=dict, description="A condition that is always applied to a table"
    )
    max_rows: int = Field(default=200, ge=1, le=10_000)
    max_cost: float = Field(default=1_000_000, gt=0, description="PostgreSQL planner cost")
    timeout_seconds: float = Field(default=5, gt=0, le=300)

    def allows(self, table: str) -> bool:
        return self.tables is None or table.lower() in {t.lower() for t in self.tables}

    def hides(self, table: str, column: str) -> bool:
        return f"{table}.{column}".lower() in {c.lower() for c in self.hidden_columns}
