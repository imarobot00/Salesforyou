import logging
from datetime import datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Approval, FollowUp, Quotation
from app.models.enums import ApprovalEntity, ApprovalStatus, FollowUpStatus, QuotationStatus
from app.services.approvals import ApprovalStateError, apply_decision
from app.services.quotation import QuotationNotFoundError

logger = logging.getLogger(__name__)

SYSTEM_REVIEWER = "system"


def list_quotations(
    session: Session,
    *,
    status: QuotationStatus | None = None,
    rfq_id: int | None = None,
    limit: int = 100,
) -> list[Quotation]:
    query = select(Quotation).order_by(Quotation.id.desc()).limit(limit)
    if status is not None:
        query = query.where(Quotation.status == status)
    if rfq_id is not None:
        query = query.where(Quotation.rfq_id == rfq_id)
    return list(session.scalars(query))


def record_outcome(
    session: Session, quotation_id: int, outcome: Literal["accepted", "declined"], *, now: datetime
) -> tuple[Quotation, list[Approval]]:
    """Record the customer's answer to a sent quotation and stop its reminders.

    Reminders not yet drafted are cancelled, and reminders waiting for review are
    rejected on the reviewer's behalf. Returns the quotation and those rejected
    approvals, so that waiting workflows can be told.
    """
    quotation = session.scalar(
        select(Quotation).where(Quotation.id == quotation_id).with_for_update()
    )
    if quotation is None:
        raise QuotationNotFoundError(quotation_id)
    if quotation.status != QuotationStatus.SENT:
        raise ApprovalStateError(
            f"Quotation {quotation.quotation_number} is {quotation.status}; "
            "an outcome can only be recorded for a sent quotation"
        )
    quotation.status = QuotationStatus(outcome)

    open_reminders = session.scalars(
        select(FollowUp).where(
            FollowUp.quotation_id == quotation.id,
            FollowUp.status.in_([FollowUpStatus.SCHEDULED, FollowUpStatus.PENDING_APPROVAL]),
        )
    ).all()
    for reminder in open_reminders:
        reminder.status = FollowUpStatus.CANCELLED
    pending = session.scalars(
        select(Approval).where(
            Approval.entity_type == ApprovalEntity.FOLLOW_UP,
            Approval.entity_id.in_([reminder.id for reminder in open_reminders]),
            Approval.status == ApprovalStatus.PENDING,
        )
    ).all()
    for approval in pending:
        apply_decision(
            session,
            approval,
            None,
            reviewer=SYSTEM_REVIEWER,
            comment=f"The customer {outcome} quotation {quotation.quotation_number}",
            now=now,
        )

    session.commit()
    logger.info(
        "Quotation %s %s; %d reminder(s) stopped",
        quotation.quotation_number,
        outcome,
        len(open_reminders),
    )
    return quotation, list(pending)
