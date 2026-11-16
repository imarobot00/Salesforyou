import hashlib
import logging
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.rfq_extraction import ExtractionError, extract_rfq, find_missing_fields
from app.llm.client import LLMClient, LLMError
from app.models import Customer, Rfq, RfqExtraction, RfqItem
from app.models.enums import RfqStatus
from app.schemas.extraction import ExtractedCustomer
from app.schemas.rfq import RfqCreate

logger = logging.getLogger(__name__)


class RfqNotFoundError(Exception):
    pass


class RfqNotReadyError(Exception):
    """The RFQ has not reached the step this operation needs."""


class IdempotencyConflictError(Exception):
    """The idempotency key was already used for a different request."""


class DuplicateRfqError(Exception):
    """The RFQ is a duplicate of another and is never processed."""


def content_hash(text: str, sender_email: str | None) -> str:
    """Identifies an enquiry regardless of letter case and spacing."""
    normalised = " ".join(text.casefold().split())
    return hashlib.sha256(f"{sender_email or ''}\n{normalised}".encode()).hexdigest()


def get_rfq(session: Session, rfq_id: int) -> Rfq:
    rfq = session.get(Rfq, rfq_id)
    if rfq is None:
        raise RfqNotFoundError(rfq_id)
    return rfq


def list_rfqs(
    session: Session, *, statuses: list[RfqStatus] | None = None, limit: int = 100
) -> list[Rfq]:
    query = select(Rfq).order_by(Rfq.id.desc()).limit(limit)
    if statuses:
        query = query.where(Rfq.status.in_(statuses))
    return list(session.scalars(query))


def lock_rfq(session: Session, rfq_id: int) -> Rfq:
    """Load an RFQ for a state-changing step. The row lock makes a concurrent call
    for the same RFQ wait, and then see what this one did."""
    rfq = session.scalar(select(Rfq).where(Rfq.id == rfq_id).with_for_update())
    if rfq is None:
        raise RfqNotFoundError(rfq_id)
    return rfq


def create_rfq(
    session: Session, request: RfqCreate, *, idempotency_key: str, duplicate_window: timedelta
) -> tuple[Rfq, bool]:
    """Store an RFQ. Returns it and whether this call created it.

    Two separate protections:
    - The idempotency key makes a retried delivery of one request return the RFQ
      that the first delivery stored.
    - The content hash catches the same enquiry arriving as a new request; it is
      stored for the record, marked as a duplicate, and not processed.
    """
    digest = content_hash(request.text, request.sender_email)

    existing = _find_by_idempotency_key(session, idempotency_key, digest)
    if existing is not None:
        return existing, False

    # Make concurrent submissions of the same content wait for each other, so
    # that exactly one of them becomes the original.
    session.execute(select(func.pg_advisory_xact_lock(func.hashtext(digest))))
    original = session.scalar(
        select(Rfq)
        .where(
            Rfq.content_hash == digest,
            Rfq.duplicate_of_id.is_(None),
            Rfq.created_at > func.now() - duplicate_window,
        )
        .order_by(Rfq.id)
        .limit(1)
    )

    rfq = Rfq(
        source=request.source,
        raw_text=request.text,
        idempotency_key=idempotency_key,
        content_hash=digest,
        status=RfqStatus.DUPLICATE if original else RfqStatus.RECEIVED,
        duplicate_of_id=original.id if original else None,
    )
    if request.sender_email:
        rfq.customer = _customer_for_sender(session, request.sender_email, request.sender_name)
    session.add(rfq)
    try:
        session.commit()
    except IntegrityError:
        # Another delivery with the same idempotency key committed first.
        session.rollback()
        existing = _find_by_idempotency_key(session, idempotency_key, digest)
        if existing is None:
            raise
        return existing, False

    if original:
        logger.info("RFQ %d stored as a duplicate of RFQ %d", rfq.id, original.id)
    return rfq, True


def extract(session: Session, rfq_id: int, llm: LLMClient) -> Rfq:
    """Run the extraction agent on a stored RFQ and save the result.

    Safe to call again: an RFQ that already has an extraction is returned as it
    is, without another LLM call. A failed RFQ is tried again.
    """
    rfq = lock_rfq(session, rfq_id)
    if rfq.status == RfqStatus.DUPLICATE:
        raise DuplicateRfqError(rfq.duplicate_of_id)
    if rfq.status not in (RfqStatus.RECEIVED, RfqStatus.FAILED):
        return rfq

    try:
        outcome = extract_rfq(rfq.raw_text, llm)
    except (LLMError, ExtractionError):
        rfq.status = RfqStatus.FAILED
        session.commit()
        raise

    extraction = outcome.extraction
    sender_email = rfq.customer.email if rfq.customer else None
    missing_fields = find_missing_fields(extraction, sender_email=sender_email)

    rfq.customer = _customer_from_extraction(session, rfq.customer, extraction.customer)
    session.add(
        RfqExtraction(
            rfq_id=rfq.id,
            payload=extraction.model_dump(mode="json"),
            missing_fields=missing_fields,
            rejected_fields=outcome.rejected_fields,
            model=outcome.model,
            prompt_version=outcome.prompt_version,
            attempts=outcome.attempts,
            latency_ms=outcome.latency_ms,
        )
    )
    session.add_all(
        RfqItem(
            rfq_id=rfq.id,
            line_number=number,
            requested_name=item.requested_name,
            quantity=item.quantity,
            requested_specs=item.specifications,
        )
        for number, item in enumerate(extraction.items, start=1)
    )
    rfq.status = RfqStatus.NEEDS_CLARIFICATION if missing_fields else RfqStatus.PROCESSED
    session.commit()
    logger.info(
        "RFQ %d extracted: %d items, status %s, %d attempt(s), %d ms",
        rfq.id,
        len(extraction.items),
        rfq.status,
        outcome.attempts,
        outcome.latency_ms,
    )
    return rfq


def _find_by_idempotency_key(session: Session, idempotency_key: str, digest: str) -> Rfq | None:
    existing = session.scalar(select(Rfq).where(Rfq.idempotency_key == idempotency_key))
    if existing is not None and existing.content_hash != digest:
        raise IdempotencyConflictError(idempotency_key)
    return existing


def _customer_for_sender(session: Session, email: str, name: str | None) -> Customer:
    customer = session.scalar(select(Customer).where(Customer.email == email))
    if customer is None:
        customer = Customer(email=email, name=name)
        session.add(customer)
    return customer


def _customer_from_extraction(
    session: Session, customer: Customer | None, details: ExtractedCustomer
) -> Customer | None:
    """Attach extracted details to a customer, never overwriting what is already known."""
    if customer is None and details.email:
        customer = session.scalar(select(Customer).where(Customer.email == details.email))
    if customer is None:
        if not any(details.model_dump().values()):
            return None
        customer = Customer(email=details.email)
        session.add(customer)
    for field in ("name", "company", "phone", "location"):
        if getattr(customer, field) is None:
            setattr(customer, field, getattr(details, field))
    return customer
