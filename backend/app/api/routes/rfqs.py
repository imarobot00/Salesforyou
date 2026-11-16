from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.agents.rfq_extraction import ExtractionError
from app.api.routes.approvals import approval_out, callback_from
from app.core.config import Settings, get_settings
from app.database.session import get_session
from app.llm.client import LLMClient, LLMError, LLMUnavailableError, get_llm_client
from app.models import Rfq
from app.models.enums import RfqStatus
from app.schemas.approval import ApprovalOut, ApprovalRequestIn
from app.schemas.lead import LeadOut
from app.schemas.quotation import QuotationOut
from app.schemas.rfq import CustomerOut, RfqCreate, RfqOut, RfqSummary
from app.services import approvals as approval_service
from app.services import lead as lead_service
from app.services import matching as matching_service
from app.services import quotation as quotation_service
from app.services import rfq as rfq_service

router = APIRouter(prefix="/rfqs", tags=["rfqs"])

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def not_found(rfq_id: int) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No RFQ with id {rfq_id}")


def summary(rfq: Rfq) -> RfqSummary:
    return RfqSummary(
        id=rfq.id,
        source=rfq.source,
        status=rfq.status,
        customer=CustomerOut.model_validate(rfq.customer) if rfq.customer else None,
        requested_products=[item.requested_name for item in rfq.items],
        blockers=rfq.blockers,
        duplicate_of_id=rfq.duplicate_of_id,
        created_at=rfq.created_at,
    )


@router.get("")
def list_rfqs(
    session: SessionDep,
    rfq_status: Annotated[list[RfqStatus] | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[RfqSummary]:
    """RFQs, newest first. `status` may be repeated."""
    return [
        summary(rfq) for rfq in rfq_service.list_rfqs(session, statuses=rfq_status, limit=limit)
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
def submit_rfq(
    request: RfqCreate,
    response: Response,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    idempotency_key: Annotated[str, Header(min_length=8, max_length=200)],
) -> RfqOut:
    """Store an RFQ. Returns 201 when stored and 200 when this Idempotency-Key was
    already used for the same request. A repeated enquiry under a new key is stored
    with status `duplicate`."""
    try:
        rfq, created = rfq_service.create_rfq(
            session,
            request,
            idempotency_key=idempotency_key,
            duplicate_window=timedelta(hours=settings.rfq_duplicate_window_hours),
        )
    except rfq_service.IdempotencyConflictError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="This Idempotency-Key was already used for a different request",
        ) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return RfqOut.model_validate(rfq)


@router.post("/{rfq_id}/extract")
def extract_rfq(
    rfq_id: int,
    session: SessionDep,
    llm: Annotated[LLMClient, Depends(get_llm_client)],
) -> RfqOut:
    """Run the extraction agent. Repeating the call returns the stored result without
    calling the LLM again. 503 means the LLM was unreachable and the call is worth
    retrying; 502 means it answered but not usably."""
    try:
        rfq = rfq_service.extract(session, rfq_id, llm)
    except rfq_service.RfqNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No RFQ with id {rfq_id}") from None
    except rfq_service.DuplicateRfqError as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"RFQ {rfq_id} is a duplicate of RFQ {error} and is not processed",
        ) from None
    except LLMUnavailableError as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)) from None
    except (LLMError, ExtractionError) as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(error)) from None
    return RfqOut.model_validate(rfq)


@router.post("/{rfq_id}/match")
def match_rfq(rfq_id: int, session: SessionDep) -> RfqOut:
    """Match each line to a catalogue product. `quotable` in the response says
    whether a quotation can be drafted; `blockers` lists what prevents it."""
    try:
        rfq = matching_service.match_rfq(session, rfq_id)
    except rfq_service.RfqNotFoundError:
        raise not_found(rfq_id) from None
    except rfq_service.RfqNotReadyError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    return RfqOut.model_validate(rfq)


@router.post("/{rfq_id}/quotation", status_code=status.HTTP_201_CREATED)
def create_quotation(
    rfq_id: int, response: Response, session: SessionDep, settings: SettingsDep
) -> QuotationOut:
    """Draft the quotation for a quotable RFQ. Returns 201 when drafted, 200 with the
    existing quotation when repeated, and 409 with the blockers when not quotable."""
    try:
        quotation, created = quotation_service.create_quotation(
            session,
            rfq_id,
            policy=quotation_service.QuotationPolicy(
                currency=settings.currency,
                tax_rate=settings.tax_rate,
                validity_days=settings.quotation_validity_days,
                terms=settings.quotation_terms,
            ),
            today=settings.now().date(),
        )
    except rfq_service.RfqNotFoundError:
        raise not_found(rfq_id) from None
    except quotation_service.RfqNotQuotableError as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"message": f"RFQ {rfq_id} cannot be quoted", "blockers": error.blockers},
        ) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return QuotationOut.model_validate(quotation)


@router.post("/{rfq_id}/lead")
def qualify_lead(rfq_id: int, session: SessionDep, settings: SettingsDep) -> LeadOut:
    """Score the RFQ as a lead from its current state. Repeating the call updates
    the stored score."""
    try:
        lead = lead_service.qualify_lead(session, rfq_id, currency=settings.currency)
    except rfq_service.RfqNotFoundError:
        raise not_found(rfq_id) from None
    except rfq_service.RfqNotReadyError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    return LeadOut.model_validate(lead)


@router.post("/{rfq_id}/clarification", status_code=status.HTTP_201_CREATED)
def request_clarification(
    rfq_id: int,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    request: ApprovalRequestIn | None = None,
) -> ApprovalOut:
    """Prepare a message asking the customer about everything that blocks a
    quotation, and queue it for human approval. Returns 201 when queued and 200
    with the existing approval when repeated."""
    try:
        approval, created = approval_service.request_clarification(
            session,
            rfq_id,
            company_name=settings.company_name,
            callback_url=callback_from(request, settings),
        )
    except rfq_service.RfqNotFoundError:
        raise not_found(rfq_id) from None
    except (rfq_service.RfqNotReadyError, approval_service.ApprovalStateError) as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return approval_out(session, approval)


@router.get("/{rfq_id}")
def get_rfq(rfq_id: int, session: SessionDep) -> RfqOut:
    try:
        rfq = rfq_service.get_rfq(session, rfq_id)
    except rfq_service.RfqNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No RFQ with id {rfq_id}") from None
    return RfqOut.model_validate(rfq)
