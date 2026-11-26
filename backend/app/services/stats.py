from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Approval, FollowUp, Lead, Quotation, Rfq, RfqExtraction
from app.models.enums import ApprovalStatus, LeadPriority, QuotationStatus

# A quotation in one of these states exists but has not gone to the customer.
PENDING_QUOTATION_STATUSES = (
    QuotationStatus.DRAFT,
    QuotationStatus.PENDING_APPROVAL,
    QuotationStatus.APPROVED,
)


def overview(session: Session, *, manual_minutes_per_rfq: int) -> dict[str, Any]:
    rfqs = _count_by(session, Rfq.status)
    quotations = _count_by(session, Quotation.status)
    leads = _count_by(session, Lead.priority)
    processed = session.scalar(select(func.count(RfqExtraction.rfq_id.distinct())))
    return {
        "rfqs_total": sum(rfqs.values()),
        "rfqs_by_status": rfqs,
        "rfqs_processed": processed,
        "quotations_total": sum(quotations.values()),
        "quotations_by_status": quotations,
        "quotations_pending": sum(
            quotations.get(status, 0) for status in PENDING_QUOTATION_STATUSES
        ),
        "leads_by_priority": leads,
        "leads_high_priority": leads.get(LeadPriority.HIGH, 0),
        "approvals_pending": session.scalar(
            select(func.count()).where(Approval.status == ApprovalStatus.PENDING)
        ),
        "follow_ups_by_status": _count_by(session, FollowUp.status),
        "manual_minutes_per_rfq": manual_minutes_per_rfq,
        "estimated_minutes_saved": processed * manual_minutes_per_rfq,
    }


def _count_by(session: Session, column: Any) -> dict[str, int]:
    return {
        str(value): count
        for value, count in session.execute(select(column, func.count()).group_by(column))
    }
