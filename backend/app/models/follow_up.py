from datetime import date, datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TimestampMixin, enum_type
from app.models.customer import Customer
from app.models.enums import FollowUpStatus, QuotationStatus
from app.models.quotation import Quotation


class FollowUp(IdMixin, TimestampMixin, Base):
    __tablename__ = "follow_ups"
    __table_args__ = (
        # Scheduling the same reminder twice for a quotation is rejected.
        UniqueConstraint("quotation_id", "sequence"),
        CheckConstraint("sequence >= 1", name="sequence_positive"),
        Index("ix_follow_ups_status_due_at", "status", "due_at"),
    )

    quotation_id: Mapped[int] = mapped_column(ForeignKey("quotations.id", ondelete="CASCADE"))
    sequence: Mapped[int] = mapped_column(Integer)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    draft: Mapped[str | None] = mapped_column(Text)
    status: Mapped[FollowUpStatus] = mapped_column(
        enum_type(FollowUpStatus, "status"), server_default=FollowUpStatus.SCHEDULED
    )

    quotation: Mapped[Quotation] = relationship()

    @property
    def quotation_number(self) -> str:
        return self.quotation.quotation_number

    @property
    def quotation_status(self) -> QuotationStatus:
        return self.quotation.status

    @property
    def valid_until(self) -> date:
        return self.quotation.valid_until

    @property
    def customer(self) -> Customer | None:
        return self.quotation.customer
