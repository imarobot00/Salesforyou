from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.exc import IntegrityError

from app.database.session import get_engine
from app.models import Approval, Base, OutboundMessage, Quotation, Rfq
from app.models.enums import ApprovalEntity, ApprovalStatus, MessageChannel, RfqSource


def make_rfq(idempotency_key: str = "key-1") -> Rfq:
    return Rfq(
        source=RfqSource.WEB_FORM,
        raw_text="I need 5 hoodies.",
        idempotency_key=idempotency_key,
        content_hash="0" * 64,
    )


def make_approval(entity_id: int = 1, status: ApprovalStatus = ApprovalStatus.PENDING) -> Approval:
    approval = Approval(
        entity_type=ApprovalEntity.QUOTATION,
        entity_id=entity_id,
        original_payload={"body": "Please find your quotation attached."},
    )
    if status != ApprovalStatus.PENDING:
        approval.status = status
        approval.decided_at = datetime.now(UTC)
        approval.reviewer = "reviewer"
        if status != ApprovalStatus.REJECTED:
            approval.final_payload = approval.original_payload
    return approval


def make_message(approval_id: int | None) -> OutboundMessage:
    return OutboundMessage(
        approval_id=approval_id,
        channel=MessageChannel.EMAIL,
        recipient="buyer@example.com",
        subject="Your quotation",
        body="Please find your quotation attached.",
    )


def test_models_match_migrations(database):
    with get_engine().connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)

    assert differences == []


def test_outbound_message_cannot_be_recorded_without_an_approval(db_session):
    db_session.add(make_message(approval_id=None))

    with pytest.raises(IntegrityError, match="approval_id"):
        db_session.flush()


@pytest.mark.parametrize("status", [ApprovalStatus.PENDING, ApprovalStatus.REJECTED])
def test_the_database_refuses_a_message_whose_approval_was_not_granted(db_session, status):
    approval = make_approval(status=status)
    db_session.add(approval)
    db_session.flush()
    db_session.add(make_message(approval.id))

    with pytest.raises(IntegrityError, match="has not been granted"):
        db_session.flush()


@pytest.mark.parametrize("change", [{"status": ApprovalStatus.APPROVED}, {"comment": "changed"}])
def test_the_database_refuses_changes_to_a_decided_approval(db_session, change):
    approval = make_approval(status=ApprovalStatus.REJECTED)
    db_session.add(approval)
    db_session.flush()
    for field, value in change.items():
        setattr(approval, field, value)
    if approval.status == ApprovalStatus.APPROVED:
        approval.final_payload = approval.original_payload

    with pytest.raises(IntegrityError, match="already decided"):
        db_session.flush()


def test_one_approval_authorises_at_most_one_outbound_message(db_session):
    approval = make_approval(status=ApprovalStatus.APPROVED)
    db_session.add(approval)
    db_session.flush()
    db_session.add(make_message(approval.id))
    db_session.flush()
    db_session.add(make_message(approval.id))

    with pytest.raises(IntegrityError, match="uq_outbound_messages_approval_id"):
        db_session.flush()


def test_an_entity_cannot_have_two_pending_approvals(db_session):
    db_session.add_all([make_approval(entity_id=7), make_approval(entity_id=7)])

    with pytest.raises(IntegrityError, match="uq_approvals_pending_entity"):
        db_session.flush()


def test_an_approval_cannot_be_approved_without_a_decision_time_and_payload(db_session):
    approval = make_approval()
    approval.status = ApprovalStatus.APPROVED
    db_session.add(approval)

    with pytest.raises(IntegrityError, match="ck_approvals_"):
        db_session.flush()


def test_the_same_idempotency_key_cannot_store_a_second_rfq(db_session):
    db_session.add_all([make_rfq("same-key"), make_rfq("same-key")])

    with pytest.raises(IntegrityError, match="uq_rfqs_idempotency_key"):
        db_session.flush()


def test_a_quotation_whose_total_does_not_add_up_is_rejected(db_session):
    rfq = make_rfq()
    db_session.add(rfq)
    db_session.flush()
    db_session.add(
        Quotation(
            quotation_number="Q-TEST-0001",
            rfq_id=rfq.id,
            currency="NPR",
            subtotal=Decimal("100.00"),
            tax_rate=Decimal("0.13"),
            tax_amount=Decimal("13.00"),
            total=Decimal("120.00"),
            valid_until=date(2030, 1, 1),
            terms="Test terms.",
        )
    )

    with pytest.raises(IntegrityError, match="ck_quotations_total_adds_up"):
        db_session.flush()
