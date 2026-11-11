from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, IdMixin, enum_type
from app.models.enums import ExecutionStatus, WorkflowName


class WorkflowExecution(IdMixin, CreatedAtMixin, Base):
    """Append-only log: one row per workflow step event."""

    __tablename__ = "workflow_executions"
    __table_args__ = (
        Index("ix_workflow_executions_workflow_created_at", "workflow", "created_at"),
    )

    workflow: Mapped[WorkflowName] = mapped_column(enum_type(WorkflowName, "workflow"))
    n8n_execution_id: Mapped[str | None] = mapped_column(String(100), index=True)
    rfq_id: Mapped[int | None] = mapped_column(
        ForeignKey("rfqs.id", ondelete="SET NULL"), index=True
    )
    step: Mapped[str] = mapped_column(String(100))
    status: Mapped[ExecutionStatus] = mapped_column(enum_type(ExecutionStatus, "status"))
    error: Mapped[str | None] = mapped_column(Text)
