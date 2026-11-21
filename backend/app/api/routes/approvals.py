from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.session import get_session
from app.evaluation import store
from app.models import Approval
from app.models.enums import ApprovalEntity, ApprovalStatus
from app.schemas.approval import ApprovalOut, ApprovalRequestIn, DecisionIn, OutboundMessageOut
from app.services import approvals as approval_service
from app.services.callbacks import DecisionNotifier, decided, get_decision_notifier

router = APIRouter(tags=["approvals"])

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def approval_out(session: Session, approval: Approval) -> ApprovalOut:
    return ApprovalOut(
        id=approval.id,
        entity_type=approval.entity_type,
        entity_id=approval.entity_id,
        status=approval.status,
        original_payload=approval.original_payload,
        final_payload=approval.final_payload,
        reviewer=approval.reviewer,
        comment=approval.comment,
        created_at=approval.created_at,
        decided_at=approval.decided_at,
        sent=approval.outbound_message is not None,
        context=approval_service.context(session, approval),
    )


def callback_from(request: ApprovalRequestIn | None, settings: Settings) -> str | None:
    """The validated URL to call when the approval is decided, if one was given."""
    if request is None or request.callback_url is None:
        return None
    try:
        return approval_service.resume_url(request.callback_url, settings.n8n_internal_url)
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from None


def announce(background: BackgroundTasks, notifier: DecisionNotifier, approval: Approval) -> None:
    """After the response is sent, wake the workflow waiting on this approval."""
    if (arguments := decided(approval)) is not None:
        background.add_task(notifier, *arguments)


def not_found(approval_id: int) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No approval with id {approval_id}")


@router.get("/approvals")
def list_approvals(
    session: SessionDep,
    approval_status: Annotated[list[ApprovalStatus] | None, Query(alias="status")] = None,
    sent: bool | None = None,
    entity_type: ApprovalEntity | None = None,
    entity_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[ApprovalOut]:
    """Approvals, oldest first. `status` may be repeated; `sent=false` with
    `status=approved&status=edited` lists messages that are cleared but not yet sent.
    `entity_type` and `entity_id` give the review history of one quotation,
    reminder or clarification."""
    approvals = approval_service.list_approvals(
        session,
        statuses=approval_status,
        sent=sent,
        entity_type=entity_type,
        entity_id=entity_id,
        limit=limit,
    )
    return [approval_out(session, approval) for approval in approvals]


@router.get("/approvals/stats")
def approval_stats(session: SessionDep) -> dict[str, Any]:
    """How often reviewers approved, edited or rejected proposed messages."""
    return store.human_review_stats(session)


@router.get("/approvals/{approval_id}")
def get_approval(approval_id: int, session: SessionDep) -> ApprovalOut:
    try:
        approval = approval_service.get_approval(session, approval_id)
    except approval_service.ApprovalNotFoundError:
        raise not_found(approval_id) from None
    return approval_out(session, approval)


@router.post("/approvals/{approval_id}/decision")
def decide(
    approval_id: int,
    decision: DecisionIn,
    session: SessionDep,
    settings: SettingsDep,
    background: BackgroundTasks,
    notifier: Annotated[DecisionNotifier, Depends(get_decision_notifier)],
) -> ApprovalOut:
    """Approve (optionally with an edited subject or body) or reject a pending
    message. A decision is final: deciding again returns 409."""
    try:
        approval = approval_service.decide(session, approval_id, decision, now=settings.now())
    except approval_service.ApprovalNotFoundError:
        raise not_found(approval_id) from None
    except approval_service.ApprovalStateError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    announce(background, notifier, approval)
    return approval_out(session, approval)


@router.post("/approvals/{approval_id}/send", status_code=status.HTTP_201_CREATED)
def send(
    approval_id: int, response: Response, session: SessionDep, settings: SettingsDep
) -> OutboundMessageOut:
    """Simulate sending an approved message by recording it in the outbox. Returns
    201 when recorded, 200 with the same message when repeated, and 409 if the
    approval is pending or rejected."""
    try:
        message, created = approval_service.send(
            session, approval_id, follow_up_days=settings.follow_up_days, now=settings.now()
        )
    except approval_service.ApprovalNotFoundError:
        raise not_found(approval_id) from None
    except approval_service.ApprovalStateError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return OutboundMessageOut.model_validate(message)


@router.get("/outbound-messages")
def list_outbound_messages(
    session: SessionDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[OutboundMessageOut]:
    """The simulated outbox, newest first."""
    return approval_service.list_outbound_messages(session, limit=limit)
