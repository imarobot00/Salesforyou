import logging
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Lead
from app.models.enums import ItemIssue, LeadPriority, MatchStatus
from app.schemas.extraction import ExtractedRfq
from app.services.lead_scoring import LeadInputs, score_lead
from app.services.pricing import line_total
from app.services.rfq import RfqNotReadyError, lock_rfq

logger = logging.getLogger(__name__)


def list_leads(
    session: Session, *, priority: LeadPriority | None = None, limit: int = 100
) -> list[Lead]:
    """Leads, highest score first."""
    query = select(Lead).order_by(Lead.score.desc(), Lead.id.desc()).limit(limit)
    if priority is not None:
        query = query.where(Lead.priority == priority)
    return list(session.scalars(query))


def qualify_lead(session: Session, rfq_id: int, *, currency: str) -> Lead:
    """Score the RFQ as a lead and store the result. An RFQ has one lead; scoring
    again replaces its values, so the score follows the RFQ's current state."""
    rfq = lock_rfq(session, rfq_id)
    if rfq.extraction is None:
        raise RfqNotReadyError(f"RFQ {rfq.id} has status '{rfq.status}'; extract it first")
    if any(item.issue == ItemIssue.NOT_MATCHED for item in rfq.items):
        raise RfqNotReadyError(f"RFQ {rfq.id} has unmatched lines; match it first")

    extraction = ExtractedRfq.model_validate(rfq.extraction.payload)
    priced = [
        item
        for item in rfq.items
        if item.match_status == MatchStatus.MATCHED
        and item.matched_product.is_active
        and item.quantity is not None
    ]
    result = score_lead(
        LeadInputs(
            estimated_value=sum(
                (line_total(item.matched_product.unit_price, item.quantity) for item in priced),
                Decimal(0),
            ),
            currency=currency,
            total_lines=len(rfq.items),
            suppliable_lines=sum(item.issue is None for item in rfq.items),
            intent=extraction.intent,
            urgency=extraction.urgency,
            missing_fields=rfq.extraction.missing_fields,
            # Once quoted there is nothing left to resolve.
            blockers=[] if rfq.quotation_exists else rfq.blockers,
        )
    )

    lead = session.scalar(select(Lead).where(Lead.rfq_id == rfq.id))
    if lead is None:
        lead = Lead(rfq_id=rfq.id)
        session.add(lead)
    lead.score = result.score
    lead.priority = result.priority
    lead.factors = result.factors
    lead.explanation = result.explanation
    lead.next_action = result.next_action
    session.commit()
    logger.info("RFQ %d scored %d (%s)", rfq.id, lead.score, lead.priority)
    return lead
