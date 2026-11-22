from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database.session import get_session
from app.models.enums import ExecutionStatus, WorkflowName
from app.schemas.workflow import WorkflowEventIn, WorkflowEventOut
from app.services import workflow_log

router = APIRouter(prefix="/workflow-executions", tags=["workflows"])

SessionDep = Annotated[Session, Depends(get_session)]


@router.post("", status_code=status.HTTP_201_CREATED)
def record_event(event: WorkflowEventIn, session: SessionDep) -> WorkflowEventOut:
    """Append one step event to the workflow execution history."""
    try:
        return workflow_log.record_event(session, event)
    except workflow_log.UnknownRfqError:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail=f"No RFQ with id {event.rfq_id}"
        ) from None


@router.get("")
def list_events(
    session: SessionDep,
    rfq_id: int | None = None,
    workflow: WorkflowName | None = None,
    event_status: Annotated[ExecutionStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[WorkflowEventOut]:
    """Workflow step events, newest first."""
    return workflow_log.list_events(
        session, rfq_id=rfq_id, workflow=workflow, status=event_status, limit=limit
    )
