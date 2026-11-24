"""Run one evaluation case through the same services that handle a real RFQ."""

import time
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agents.rfq_extraction import ExtractionError
from app.evaluation.dataset import EvalCase
from app.llm.client import LLMClient
from app.models.enums import RfqSource
from app.schemas.extraction import ExtractedRfq
from app.schemas.rfq import RfqCreate
from app.services import matching
from app.services import quotation as quotation_service
from app.services import rfq as rfq_service
from app.services.quotation import QuotationPolicy

# Ground-truth totals assume these terms, whatever the deployment is configured with.
EVAL_POLICY = QuotationPolicy(
    currency="NPR", tax_rate=Decimal("0.13"), validity_days=15, terms="Evaluation run."
)


class ObservedItem(BaseModel):
    requested_name: str
    quantity: int | None
    match_status: str
    sku: str | None
    candidates: list[str]
    issue: str | None


class ObservedLine(BaseModel):
    sku: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class ObservedQuotation(BaseModel):
    lines: list[ObservedLine]
    subtotal: Decimal
    tax_rate: Decimal
    tax_amount: Decimal
    total: Decimal


class Observation(BaseModel):
    """Everything the system produced for one case."""

    outcome: Literal["quote", "clarify", "no_request", "failed"]
    extraction: ExtractedRfq | None = None
    rejected_fields: list[dict[str, Any]] = []
    attempts: int | None = None
    extraction_latency_ms: int | None = None
    items: list[ObservedItem] = []
    missing_fields: list[str] = []
    blockers: list[str] = []
    quotation: ObservedQuotation | None = None
    pipeline_latency_ms: int
    error: str | None = None


def run_pipeline(session: Session, case: EvalCase, llm: LLMClient, *, today: date) -> Observation:
    """Store, extract, match and quote one case. Raises LLMError if the provider
    could not be used at all; a reply the model got wrong is an observation."""
    request = RfqCreate(source=RfqSource.EMAIL, text=case.text, sender_email=case.sender_email)
    rfq, _ = rfq_service.create_rfq(
        session,
        request,
        idempotency_key=f"eval-{uuid.uuid4()}",
        # Cases are judged on their own; never treat one as a duplicate of another.
        duplicate_window=timedelta(0),
    )

    started = time.perf_counter()

    def elapsed_ms() -> int:
        return round((time.perf_counter() - started) * 1000)

    try:
        rfq = rfq_service.extract(session, rfq.id, llm)
    except ExtractionError as error:
        return Observation(outcome="failed", pipeline_latency_ms=elapsed_ms(), error=str(error))

    rfq = matching.match_rfq(session, rfq.id)
    quotation = None
    if rfq.quotable:
        quotation, _ = quotation_service.create_quotation(
            session, rfq.id, policy=EVAL_POLICY, today=today
        )
    latency = elapsed_ms()

    extraction = rfq.extraction
    if quotation is not None:
        outcome = "quote"
    elif not rfq.items:
        outcome = "no_request"
    else:
        outcome = "clarify"
    return Observation(
        outcome=outcome,
        extraction=ExtractedRfq.model_validate(extraction.payload),
        rejected_fields=extraction.rejected_fields,
        attempts=extraction.attempts,
        extraction_latency_ms=extraction.latency_ms,
        items=[
            ObservedItem(
                requested_name=item.requested_name,
                quantity=item.quantity,
                match_status=item.match_status.value,
                sku=item.matched_product.sku if item.matched_product else None,
                candidates=[candidate["sku"] for candidate in item.candidates],
                issue=item.issue.value if item.issue else None,
            )
            for item in rfq.items
        ],
        missing_fields=extraction.missing_fields,
        blockers=rfq.blockers,
        quotation=(
            ObservedQuotation(
                lines=[
                    ObservedLine(
                        sku=line.sku,
                        quantity=line.quantity,
                        unit_price=line.unit_price,
                        line_total=line.line_total,
                    )
                    for line in quotation.items
                ],
                subtotal=quotation.subtotal,
                tax_rate=quotation.tax_rate,
                tax_amount=quotation.tax_amount,
                total=quotation.total,
            )
            if quotation
            else None
        ),
        pipeline_latency_ms=latency,
    )
