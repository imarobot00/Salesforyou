from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.routes.approvals import announce, approval_out, callback_from
from app.core.config import Settings, get_settings
from app.database.session import get_session
from app.models.enums import QuotationStatus
from app.schemas.approval import ApprovalOut, ApprovalRequestIn, OutcomeIn
from app.schemas.quotation import QuotationOut
from app.services import approvals as approval_service
from app.services import outcomes as outcome_service
from app.services import quotation as quotation_service
from app.services.callbacks import DecisionNotifier, get_decision_notifier

router = APIRouter(prefix="/quotations", tags=["quotations"])

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def not_found(quotation_id: int) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No quotation with id {quotation_id}")


@router.get("")
def list_quotations(
    session: SessionDep,
    quotation_status: Annotated[QuotationStatus | None, Query(alias="status")] = None,
    rfq_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[QuotationOut]:
    """Quotations, newest first, optionally only those with one status or for one RFQ."""
    return outcome_service.list_quotations(
        session, status=quotation_status, rfq_id=rfq_id, limit=limit
    )


@router.get("/{quotation_id}")
def get_quotation(quotation_id: int, session: SessionDep) -> QuotationOut:
    try:
        quotation = quotation_service.get_quotation(session, quotation_id)
    except quotation_service.QuotationNotFoundError:
        raise not_found(quotation_id) from None
    return QuotationOut.model_validate(quotation)


@router.post("/{quotation_id}/approval", status_code=status.HTTP_201_CREATED)
def request_approval(
    quotation_id: int,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    request: ApprovalRequestIn | None = None,
) -> ApprovalOut:
    """Queue the quotation's message for human approval. Returns 201 when queued
    and 200 with the existing approval when repeated."""
    try:
        approval, created = approval_service.request_quotation_approval(
            session,
            quotation_id,
            company_name=settings.company_name,
            now=settings.now(),
            callback_url=callback_from(request, settings),
        )
    except quotation_service.QuotationNotFoundError:
        raise not_found(quotation_id) from None
    except approval_service.ApprovalStateError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return approval_out(session, approval)


@router.post("/{quotation_id}/outcome")
def record_outcome(
    quotation_id: int,
    outcome: OutcomeIn,
    session: SessionDep,
    settings: SettingsDep,
    background: BackgroundTasks,
    notifier: Annotated[DecisionNotifier, Depends(get_decision_notifier)],
) -> QuotationOut:
    """Record that the customer accepted or declined a sent quotation. Its
    remaining reminders are cancelled. This does not change stock."""
    try:
        quotation, rejected = outcome_service.record_outcome(
            session, quotation_id, outcome.outcome, now=settings.now()
        )
    except quotation_service.QuotationNotFoundError:
        raise not_found(quotation_id) from None
    except approval_service.ApprovalStateError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    for approval in rejected:
        announce(background, notifier, approval)
    return QuotationOut.model_validate(quotation)
