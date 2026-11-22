from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Rfq, WorkflowExecution
from app.models.enums import ExecutionStatus, WorkflowName
from app.schemas.workflow import WorkflowEventIn


class UnknownRfqError(Exception):
    pass


def record_event(session: Session, event: WorkflowEventIn) -> WorkflowExecution:
    if event.rfq_id is not None and session.get(Rfq, event.rfq_id) is None:
        raise UnknownRfqError(event.rfq_id)
    row = WorkflowExecution(**event.model_dump())
    session.add(row)
    session.commit()
    return row


def list_events(
    session: Session,
    *,
    rfq_id: int | None = None,
    workflow: WorkflowName | None = None,
    status: ExecutionStatus | None = None,
    limit: int = 100,
) -> list[WorkflowExecution]:
    query = select(WorkflowExecution).order_by(WorkflowExecution.id.desc()).limit(limit)
    if rfq_id is not None:
        query = query.where(WorkflowExecution.rfq_id == rfq_id)
    if workflow is not None:
        query = query.where(WorkflowExecution.workflow == workflow)
    if status is not None:
        query = query.where(WorkflowExecution.status == status)
    return list(session.scalars(query))
