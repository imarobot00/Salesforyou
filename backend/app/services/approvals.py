"""Human approval of everything that would leave the system.

A message is proposed (pending), decided by a reviewer (approved, edited or
rejected), and only then can it be sent. Sending is simulated: it writes a row
to the outbox and nothing else.
"""

import logging
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Approval, Customer, FollowUp, OutboundMessage, Quotation, Rfq
from app.models.enums import (
    ApprovalEntity,
    ApprovalStatus,
    FollowUpStatus,
    ItemIssue,
    MessageChannel,
    QuotationStatus,
    RfqStatus,
)
from app.schemas.approval import DecisionIn
from app.services import messages
from app.services.quotation import QuotationNotFoundError
from app.services.rfq import RfqNotReadyError, lock_rfq

logger = logging.getLogger(__name__)


class ApprovalNotFoundError(Exception):
    pass


class ApprovalStateError(Exception):
    """The requested step does not fit the current state."""


class ApprovalNotGrantedError(ApprovalStateError):
    """Sending was attempted without an approval."""


def get_approval(session: Session, approval_id: int) -> Approval:
    approval = session.get(Approval, approval_id)
    if approval is None:
        raise ApprovalNotFoundError(approval_id)
    return approval


def list_approvals(
    session: Session,
    *,
    statuses: list[ApprovalStatus] | None = None,
    sent: bool | None = None,
    entity_type: ApprovalEntity | None = None,
    entity_id: int | None = None,
    limit: int = 100,
) -> list[Approval]:
    query = select(Approval).order_by(Approval.id).limit(limit)
    if entity_type is not None:
        query = query.where(Approval.entity_type == entity_type)
    if entity_id is not None:
        query = query.where(Approval.entity_id == entity_id)
    if statuses:
        query = query.where(Approval.status.in_(statuses))
    if sent is not None:
        has_message = Approval.outbound_message.has()
        query = query.where(has_message if sent else ~has_message)
    return list(session.scalars(query))


def list_outbound_messages(session: Session, *, limit: int = 50) -> list[OutboundMessage]:
    return list(
        session.scalars(select(OutboundMessage).order_by(OutboundMessage.id.desc()).limit(limit))
    )


def latest_approval(
    session: Session, entity_type: ApprovalEntity, entity_id: int
) -> Approval | None:
    return session.scalar(
        select(Approval)
        .where(Approval.entity_type == entity_type, Approval.entity_id == entity_id)
        .order_by(Approval.id.desc())
        .limit(1)
    )


N8N_RESUME_PATH = "/webhook-waiting/"


def resume_url(callback_url: str, n8n_internal_url: str) -> str:
    """Turn the resume URL a waiting n8n execution reports into one the backend
    will call. Only the path and query are taken from the caller; the host always
    comes from configuration, so a caller cannot point the backend elsewhere."""
    parts = urlsplit(callback_url)
    if not parts.path.startswith(N8N_RESUME_PATH) or parts.path == N8N_RESUME_PATH:
        raise ValueError(f"callback_url must be an n8n resume URL under {N8N_RESUME_PATH}")
    query = f"?{parts.query}" if parts.query else ""
    return f"{n8n_internal_url.rstrip('/')}{parts.path}{query}"


def attach_callback(approval: Approval, callback_url: str | None) -> None:
    """Point a pending approval at the workflow execution now waiting for it."""
    if callback_url and approval.status == ApprovalStatus.PENDING:
        approval.callback_url = callback_url


def request_approval(
    session: Session,
    entity_type: ApprovalEntity,
    entity_id: int,
    payload: dict[str, Any],
    callback_url: str | None = None,
) -> tuple[Approval, bool]:
    """Queue a message for review. Returns the approval and whether it is new.

    The caller must hold a row lock on the entity. An entity's latest approval is
    reused unless it was rejected, so repeating a request never queues a second
    message; only a rejection opens the way for a new proposal.
    """
    latest = latest_approval(session, entity_type, entity_id)
    if latest is not None and latest.status != ApprovalStatus.REJECTED:
        attach_callback(latest, callback_url)
        return latest, False
    approval = Approval(
        entity_type=entity_type,
        entity_id=entity_id,
        original_payload=payload,
        callback_url=callback_url,
    )
    session.add(approval)
    return approval, True


def request_quotation_approval(
    session: Session,
    quotation_id: int,
    *,
    company_name: str,
    now: datetime,
    callback_url: str | None = None,
) -> tuple[Approval, bool]:
    quotation = session.scalar(
        select(Quotation).where(Quotation.id == quotation_id).with_for_update()
    )
    if quotation is None:
        raise QuotationNotFoundError(quotation_id)
    if quotation.valid_until < now.date():
        raise ApprovalStateError(f"Quotation {quotation.quotation_number} has expired")

    approval, created = request_approval(
        session,
        ApprovalEntity.QUOTATION,
        quotation.id,
        {
            "recipient": _recipient(quotation.customer),
            "subject": messages.quotation_subject(quotation, company_name),
            # The quotation itself is appended when the message is sent.
            "body": messages.quotation_cover_note(quotation, company_name),
            "generated_by": "template",
        },
        callback_url,
    )
    if created:
        quotation.status = QuotationStatus.PENDING_APPROVAL
    session.commit()
    return approval, created


def request_clarification(
    session: Session, rfq_id: int, *, company_name: str, callback_url: str | None = None
) -> tuple[Approval, bool]:
    rfq = lock_rfq(session, rfq_id)
    _require_clarifiable(rfq)
    approval, created = request_approval(
        session,
        ApprovalEntity.CLARIFICATION,
        rfq.id,
        {
            "recipient": _recipient(rfq.customer),
            "subject": messages.clarification_subject(rfq),
            "body": messages.clarification_body(rfq, company_name),
            "generated_by": "template",
        },
        callback_url,
    )
    session.commit()
    return approval, created


def decide(session: Session, approval_id: int, decision: DecisionIn, *, now: datetime) -> Approval:
    approval = _lock(session, approval_id)
    if approval.status != ApprovalStatus.PENDING:
        raise ApprovalStateError(f"Approval {approval.id} was already {approval.status}")

    final = None
    if decision.decision == "approve":
        edits = {
            field: value
            for field in ("subject", "body")
            if (value := getattr(decision, field)) is not None
        }
        final = approval.original_payload | edits
    apply_decision(
        session, approval, final, reviewer=decision.reviewer, comment=decision.comment, now=now
    )
    session.commit()
    return approval


def apply_decision(
    session: Session,
    approval: Approval,
    final_payload: dict[str, Any] | None,
    *,
    reviewer: str,
    comment: str | None,
    now: datetime,
) -> None:
    """Record a decision on a pending approval and update what it was about.
    `final_payload` is the authorised message, or None to reject. Does not commit."""
    if final_payload is None:
        approval.status = ApprovalStatus.REJECTED
    else:
        approval.final_payload = final_payload
        approval.status = (
            ApprovalStatus.EDITED
            if final_payload != approval.original_payload
            else ApprovalStatus.APPROVED
        )
    approval.reviewer = reviewer
    approval.comment = comment
    approval.decided_at = now

    entity = _entity(session, approval)
    if isinstance(entity, Quotation):
        entity.status = QuotationStatus.APPROVED if approval.granted else QuotationStatus.REJECTED
    elif isinstance(entity, FollowUp):
        if approval.granted:
            entity.draft = approval.final_payload["body"]
        else:
            entity.status = FollowUpStatus.CANCELLED
    logger.info(
        "Approval %d (%s %d) %s by %s",
        approval.id,
        approval.entity_type,
        approval.entity_id,
        approval.status,
        approval.reviewer,
    )


def send(
    session: Session, approval_id: int, *, follow_up_days: list[int], now: datetime
) -> tuple[OutboundMessage, bool]:
    """Record the approved message in the outbox. Returns it and whether this
    call recorded it. An approval sends at most one message, so repeating the
    call returns the first."""
    approval = _lock(session, approval_id)
    if approval.outbound_message is not None:
        return approval.outbound_message, False
    if not approval.granted:
        raise ApprovalNotGrantedError(
            f"Approval {approval.id} is {approval.status}; nothing can be sent"
        )

    payload = approval.final_payload
    body = payload["body"]
    entity = _entity(session, approval)
    if isinstance(entity, Quotation):
        if entity.valid_until < now.date():
            raise ApprovalStateError(f"Quotation {entity.quotation_number} has expired")
        body = f"{body}\n\n{messages.render_quotation(entity)}"
        entity.status = QuotationStatus.SENT
        _schedule_follow_ups(session, entity, follow_up_days, now)
    elif isinstance(entity, FollowUp):
        if entity.quotation.status != QuotationStatus.SENT:
            raise ApprovalStateError(
                f"Quotation {entity.quotation.quotation_number} is no longer awaiting a reply"
            )
        entity.status = FollowUpStatus.SENT

    message = OutboundMessage(
        approval=approval,
        channel=MessageChannel.EMAIL,
        recipient=payload["recipient"],
        subject=payload["subject"],
        body=body,
    )
    session.add(message)
    session.commit()
    logger.info(
        "Simulated send of message %d to %s (approval %d)",
        message.id,
        message.recipient,
        approval.id,
    )
    return message, True


def context(session: Session, approval: Approval) -> dict[str, Any]:
    """What a reviewer needs to see alongside the message."""
    entity = _entity(session, approval)
    if isinstance(entity, Quotation):
        return {
            "rfq_id": entity.rfq_id,
            "quotation_id": entity.id,
            "quotation_number": entity.quotation_number,
            "quotation_text": messages.render_quotation(entity),
        }
    if isinstance(entity, FollowUp):
        return {
            "rfq_id": entity.quotation.rfq_id,
            "quotation_id": entity.quotation_id,
            "quotation_number": entity.quotation.quotation_number,
            "follow_up_id": entity.id,
            "reminder_number": entity.sequence,
        }
    return {"rfq_id": entity.id, "blockers": entity.blockers, "rfq_text": entity.raw_text}


def _lock(session: Session, approval_id: int) -> Approval:
    approval = session.scalar(select(Approval).where(Approval.id == approval_id).with_for_update())
    if approval is None:
        raise ApprovalNotFoundError(approval_id)
    return approval


def _entity(session: Session, approval: Approval) -> Quotation | FollowUp | Rfq:
    model = {
        ApprovalEntity.QUOTATION: Quotation,
        ApprovalEntity.FOLLOW_UP: FollowUp,
        ApprovalEntity.CLARIFICATION: Rfq,
    }[approval.entity_type]
    return session.get_one(model, approval.entity_id)


def _recipient(customer: Customer | None) -> str:
    if customer is None or not customer.email:
        raise ApprovalStateError(
            "The customer has no email address, so no message can be prepared for them"
        )
    return customer.email


def _require_clarifiable(rfq: Rfq) -> None:
    if rfq.extraction is None:
        raise RfqNotReadyError(f"RFQ {rfq.id} has status '{rfq.status}'; extract it first")
    if any(item.issue == ItemIssue.NOT_MATCHED for item in rfq.items):
        raise RfqNotReadyError(f"RFQ {rfq.id} has unmatched lines; match it first")
    if rfq.status == RfqStatus.QUOTED or not rfq.blockers:
        raise ApprovalStateError(f"RFQ {rfq.id} has nothing to clarify")


def _schedule_follow_ups(
    session: Session, quotation: Quotation, days: list[int], now: datetime
) -> None:
    """One reminder per configured day, as long as the quotation is still valid then."""
    for sequence, offset in enumerate(sorted(days), start=1):
        due_at = now + timedelta(days=offset)
        if due_at.date() <= quotation.valid_until:
            session.add(FollowUp(quotation=quotation, sequence=sequence, due_at=due_at))
