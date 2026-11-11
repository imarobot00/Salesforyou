from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TimestampMixin, enum_type
from app.models.customer import Customer
from app.models.enums import LeadPriority, RfqStatus
from app.models.rfq import Rfq


class Lead(IdMixin, TimestampMixin, Base):
    __tablename__ = "leads"
    __table_args__ = (CheckConstraint("score >= 0 AND score <= 100", name="score_in_range"),)

    rfq_id: Mapped[int] = mapped_column(ForeignKey("rfqs.id"), unique=True)
    score: Mapped[int] = mapped_column(Integer)
    priority: Mapped[LeadPriority] = mapped_column(enum_type(LeadPriority, "priority"), index=True)
    # Points awarded per scoring factor, so every score can be explained.
    factors: Mapped[dict[str, Any]] = mapped_column(JSONB)
    explanation: Mapped[str] = mapped_column(Text)
    next_action: Mapped[str] = mapped_column(String(300))

    rfq: Mapped[Rfq] = relationship()

    @property
    def customer(self) -> Customer | None:
        return self.rfq.customer

    @property
    def rfq_status(self) -> RfqStatus:
        return self.rfq.status
