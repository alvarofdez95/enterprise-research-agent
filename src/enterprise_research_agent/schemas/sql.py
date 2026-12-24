"""Structured output schema for LLM-generated read-only SQL queries."""

from pydantic import BaseModel, Field, field_validator


class GeneratedSQL(BaseModel):
    """Structured NL-to-SQL output validated by SQLGuard before execution."""

    sql: str = Field(
        min_length=1,
        max_length=4000,
        description="Single read-only SELECT or WITH...SELECT query over allowed tables.",
    )
    rationale: str = Field(
        min_length=1,
        max_length=1000,
        description="Short explanation of how this query answers the business question.",
    )
    title: str | None = Field(
        default=None,
        max_length=160,
        description="Optional short descriptive title for the query result.",
    )

    @field_validator("sql", "rationale")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field cannot be blank.")
        return stripped

    @field_validator("title")
    @classmethod
    def _strip_optional_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None
