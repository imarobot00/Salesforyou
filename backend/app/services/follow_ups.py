import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.follow_up import FollowUpFacts, draft_follow_up
from app.llm.client import LLMClient
from app.models import Approval, FollowUp, OutboundMessage, Quotation
from app.models.enums import ApprovalEntity, FollowUpStatus, QuotationStatus
from app.services import messages
from app.services.approvals import (
    ApprovalStateError,
    attach_callback,
    latest_approval,
    request_approval,
)

logger = logging.getLogger(__name__)


class FollowUpNotFoundError(Exception):
    pass


def due_follow_ups(session: Session, *, now: datetime) -> list[FollowUp]:
    """Reminders that have fallen due for quotations that were sent and are still valid."""
    return list(
        session.scalars(
            select(FollowUp)
            .join(FollowUp.quotation)
            .where(
                FollowUp.status == FollowUpStatus.SCHEDULED,
                FollowUp.due_at <= now,
                Quotation.status == QuotationStatus.SENT,
                Quotation.valid_until >= now.date(),
            )
            .order_by(FollowUp.due_at, FollowUp.id)
        )
    )


def list_follow_ups(
    session: Session, *, statuses: list[FollowUpStatus] | None = None, limit: int = 200
) -> list[FollowUp]:
    """Reminders in the order they fall due."""
    query = select(FollowUp).order_by(FollowUp.due_at, FollowUp.id).limit(limit)
    if statuses:
        query = query.where(FollowUp.status.in_(statuses))
    return list(session.scalars(query))


def draft(
    session: Session,
    follow_up_id: int,
    llm: LLMClient,
    *,
    company_name: str,
    now: datetime,
    callback_url: str | None = None,
) -> tuple[Approval, bool]:
    """Write the reminder and queue it for review. Returns the approval and
    whether it is new; repeating the call returns the approval already queued."""
    follow_up = session.scalar(
        select(FollowUp).where(FollowUp.id == follow_up_id).with_for_update()
    )
    if follow_up is None:
        raise FollowUpNotFoundError(follow_up_id)
    quotation = follow_up.quotation

    if follow_up.status == FollowUpStatus.CANCELLED:
        raise ApprovalStateError(f"Follow-up {follow_up.id} was cancelled")
    if follow_up.status != FollowUpStatus.SCHEDULED:
        # Already drafted; no second LLM call and no second message.
        approval = latest_approval(session, ApprovalEntity.FOLLOW_UP, follow_up.id)
        attach_callback(approval, callback_url)
        session.commit()
        return approval, False
    if quotation.status != QuotationStatus.SENT or quotation.valid_until < now.date():
        raise ApprovalStateError(f"Quotation {quotation.quotation_number} is not awaiting a reply")

    written = draft_follow_up(_facts(session, follow_up, company_name, now), llm)
    follow_up.draft = written.body
    follow_up.status = FollowUpStatus.PENDING_APPROVAL
    approval, created = request_approval(
        session,
        ApprovalEntity.FOLLOW_UP,
        follow_up.id,
        {
            "recipient": quotation.customer.email,
            "subject": written.subject,
            "body": written.body,
            "generated_by": written.generated_by,
        },
        callback_url,
    )
    session.commit()
    return approval, created


def _facts(
    session: Session, follow_up: FollowUp, company_name: str, now: datetime
) -> FollowUpFacts:
    quotation = follow_up.quotation
    sent_at = session.scalar(
        select(OutboundMessage.sent_at)
        .join(OutboundMessage.approval)
        .where(
            Approval.entity_type == ApprovalEntity.QUOTATION,
            Approval.entity_id == quotation.id,
        )
    )
    return FollowUpFacts(
        greeting=messages.greeting(quotation.customer),
        quotation_number=quotation.quotation_number,
        sent_on=messages.format_date(sent_at.astimezone(now.tzinfo).date()),
        valid_until=messages.format_date(quotation.valid_until),
        product_names=[item.product_name for item in quotation.items],
        reminder_number=follow_up.sequence,
        sign_off=f"Kind regards,\n{company_name}",
    )
