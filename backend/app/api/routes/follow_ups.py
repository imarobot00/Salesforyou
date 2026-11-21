from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.routes.approvals import approval_out, callback_from
from app.core.config import Settings, get_settings
from app.database.session import get_session
from app.llm.client import LLMClient, get_llm_client
from app.models.enums import FollowUpStatus
from app.schemas.approval import ApprovalOut, ApprovalRequestIn, FollowUpDetail, FollowUpOut
from app.services import approvals as approval_service
from app.services import follow_ups as follow_up_service

router = APIRouter(prefix="/follow-ups", tags=["follow-ups"])

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@router.get("")
def list_follow_ups(
    session: SessionDep,
    follow_up_status: Annotated[list[FollowUpStatus] | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[FollowUpDetail]:
    """Reminders with their quotations, in the order they fall due. `status` may
    be repeated."""
    return follow_up_service.list_follow_ups(session, statuses=follow_up_status, limit=limit)


@router.get("/due")
def due_follow_ups(session: SessionDep, settings: SettingsDep) -> list[FollowUpOut]:
    """Reminders that have fallen due for sent quotations that are still valid."""
    return follow_up_service.due_follow_ups(session, now=settings.now())


@router.post("/{follow_up_id}/draft", status_code=status.HTTP_201_CREATED)
def draft_follow_up(
    follow_up_id: int,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    llm: Annotated[LLMClient, Depends(get_llm_client)],
    request: ApprovalRequestIn | None = None,
) -> ApprovalOut:
    """Write the reminder and queue it for approval. Returns 201 when queued and
    200 with the existing approval when repeated."""
    try:
        approval, created = follow_up_service.draft(
            session,
            follow_up_id,
            llm,
            company_name=settings.company_name,
            now=settings.now(),
            callback_url=callback_from(request, settings),
        )
    except follow_up_service.FollowUpNotFoundError:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail=f"No follow-up with id {follow_up_id}"
        ) from None
    except approval_service.ApprovalStateError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return approval_out(session, approval)
