from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, IdMixin, enum_type
from app.models.enums import ApprovalEntity, ApprovalStatus, MessageChannel


class Approval(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "approvals"
    __table_args__ = (
        CheckConstraint(
            "(status = 'pending') = (decided_at IS NULL)", name="decided_at_matches_status"
        ),
        CheckConstraint(
            "status NOT IN ('approved', 'edited') OR final_payload IS NOT NULL",
            name="approved_has_final_payload",
        ),
        # At most one open approval per entity, so a retried request cannot queue a second.
        Index(
            "uq_approvals_pending_entity",
            "entity_type",
            "entity_id",
            unique=True,
            postgresql_where="status = 'pending'",
        ),
    )

    entity_type: Mapped[ApprovalEntity] = mapped_column(enum_type(ApprovalEntity, "entity_type"))
    entity_id: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[ApprovalStatus] = mapped_column(
        enum_type(ApprovalStatus, "status"), server_default=ApprovalStatus.PENDING, index=True
    )
    # What the system proposed, and what the reviewer authorised (differs when edited).
    original_payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    final_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    reviewer: Mapped[str | None] = mapped_column(String(100))
    comment: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Where to announce the decision, so a waiting workflow can continue.
    callback_url: Mapped[str | None] = mapped_column(Text)

    outbound_message: Mapped["OutboundMessage | None"] = relationship(back_populates="approval")

    @property
    def granted(self) -> bool:
        return self.status in (ApprovalStatus.APPROVED, ApprovalStatus.EDITED)


class OutboundMessage(IdMixin, Base):
    """Simulated outbox. Nothing is actually sent; a row records what would have been."""

    __tablename__ = "outbound_messages"

    # Required and unique: no message without an approval, and one message per approval.
    approval_id: Mapped[int] = mapped_column(ForeignKey("approvals.id"), unique=True)
    channel: Mapped[MessageChannel] = mapped_column(enum_type(MessageChannel, "channel"))
    recipient: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    approval: Mapped[Approval] = relationship(back_populates="outbound_message")
