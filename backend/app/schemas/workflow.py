from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import ExecutionStatus, WorkflowName


class WorkflowEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    workflow: WorkflowName
    n8n_execution_id: str | None = Field(default=None, min_length=1, max_length=100)
    rfq_id: int | None = None
    step: str = Field(min_length=1, max_length=100)
    status: ExecutionStatus
    error: str | None = Field(default=None, max_length=5000)


class WorkflowEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workflow: WorkflowName
    n8n_execution_id: str | None
    rfq_id: int | None
    step: str
    status: ExecutionStatus
    error: str | None
    created_at: datetime
