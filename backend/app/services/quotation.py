import logging
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Quotation, QuotationItem
from app.models.enums import RfqStatus
from app.services.pricing import calculate_totals, line_total
from app.services.rfq import lock_rfq

logger = logging.getLogger(__name__)


class QuotationNotFoundError(Exception):
    pass


class RfqNotQuotableError(Exception):
    def __init__(self, blockers: list[str]) -> None:
        super().__init__(", ".join(blockers))
        self.blockers = blockers


@dataclass(frozen=True)
class QuotationPolicy:
    currency: str
    tax_rate: Decimal
    validity_days: int
    terms: str


def get_quotation(session: Session, quotation_id: int) -> Quotation:
    quotation = session.get(Quotation, quotation_id)
    if quotation is None:
        raise QuotationNotFoundError(quotation_id)
    return quotation


def create_quotation(
    session: Session, rfq_id: int, *, policy: QuotationPolicy, today: date
) -> tuple[Quotation, bool]:
    """Draft the quotation for an RFQ. Returns it and whether this call created it.

    An RFQ has at most one quotation, so repeating the call returns the first.
    Every line must be quotable; there are no partial quotations. Names, SKUs and
    prices are copied from the catalogue as it is now. Stock is checked, not reserved.
    """
    rfq = lock_rfq(session, rfq_id)
    existing = session.scalar(select(Quotation).where(Quotation.rfq_id == rfq.id))
    if existing is not None:
        return existing, False
    if not rfq.quotable:
        raise RfqNotQuotableError(rfq.blockers or [f"status_{rfq.status}"])

    lines = [
        QuotationItem(
            line_number=number,
            product_id=item.matched_product.id,
            sku=item.matched_product.sku,
            product_name=item.matched_product.name,
            unit=item.matched_product.unit,
            quantity=item.quantity,
            unit_price=item.matched_product.unit_price,
            line_total=line_total(item.matched_product.unit_price, item.quantity),
        )
        for number, item in enumerate(rfq.items, start=1)
    ]
    totals = calculate_totals((line.line_total for line in lines), policy.tax_rate)

    quotation = Quotation(
        quotation_number=f"QT-{rfq.id:06d}",
        rfq=rfq,
        currency=policy.currency,
        subtotal=totals.subtotal,
        tax_rate=policy.tax_rate,
        tax_amount=totals.tax_amount,
        total=totals.total,
        valid_until=today + timedelta(days=policy.validity_days),
        terms=policy.terms,
        items=lines,
    )
    session.add(quotation)
    rfq.status = RfqStatus.QUOTED
    session.commit()
    logger.info(
        "Quotation %s drafted for RFQ %d: %d lines, total %s %s",
        quotation.quotation_number,
        rfq.id,
        len(lines),
        quotation.currency,
        quotation.total,
    )
    return quotation, True
