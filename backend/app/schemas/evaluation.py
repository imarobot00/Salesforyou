from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import EvalRunStatus


class EvalRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Evaluate another model of the configured provider instead of the default.
    model: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[\w./:-]+$")


class EvalRunOut(BaseModel):
    id: int
    status: EvalRunStatus
    model: str
    prompt_version: str
    dataset_version: str
    is_baseline: bool
    total_cases: int
    completed_cases: int
    started_at: datetime
    finished_at: datetime | None
    # The metrics; null until the run completes.
    summary: dict[str, Any] | None
    by_category: dict[str, Any] | None
    # The verdict against the thresholds and the baseline at the time of the run.
    regression: dict[str, Any] | None
    human_review: dict[str, Any] | None
    error: str | None


class EvalCaseOut(BaseModel):
    case_id: str
    category: str
    passed: bool
    problems: list[str]
    hallucinations: list[str]
    latency_ms: int | None
    error: str | None
    expected: dict[str, Any]
    actual: dict[str, Any] | None
