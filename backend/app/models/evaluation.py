from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, enum_type
from app.models.enums import EvalRunStatus


class EvalRun(IdMixin, Base):
    __tablename__ = "eval_runs"
    __table_args__ = (
        CheckConstraint("total_cases >= 0", name="total_cases_non_negative"),
        # Only one run can be the baseline that regressions are measured against.
        Index(
            "uq_eval_runs_single_baseline",
            "is_baseline",
            unique=True,
            postgresql_where="is_baseline",
        ),
    )

    status: Mapped[EvalRunStatus] = mapped_column(
        enum_type(EvalRunStatus, "status"), server_default=EvalRunStatus.RUNNING
    )
    # Hash of the dataset file, so runs on different datasets are never compared.
    dataset_version: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(50))
    total_cases: Mapped[int] = mapped_column(Integer)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    is_baseline: Mapped[bool] = mapped_column(Boolean, server_default="false")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvalCaseResult(IdMixin, Base):
    __tablename__ = "eval_case_results"
    __table_args__ = (UniqueConstraint("eval_run_id", "case_id"),)

    eval_run_id: Mapped[int] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"))
    case_id: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(50))
    passed: Mapped[bool] = mapped_column(Boolean)
    expected: Mapped[dict[str, Any]] = mapped_column(JSONB)
    actual: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
