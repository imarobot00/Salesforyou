from datetime import date
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TimestampMixin, enum_type
from app.models.customer import Customer
from app.models.enums import QuotationStatus
from app.models.rfq import Rfq


class Quotation(IdMixin, TimestampMixin, Base):
    __tablename__ = "quotations"
    __table_args__ = (
        CheckConstraint("subtotal >= 0", name="subtotal_non_negative"),
        CheckConstraint("tax_rate >= 0 AND tax_rate <= 1", name="tax_rate_is_fraction"),
        CheckConstraint("tax_amount >= 0", name="tax_amount_non_negative"),
        CheckConstraint("total = subtotal + tax_amount", name="total_adds_up"),
    )

    quotation_number: Mapped[str] = mapped_column(String(30), unique=True)
    # One quotation per RFQ, so re-running the quotation step cannot create a second.
    rfq_id: Mapped[int] = mapped_column(ForeignKey("rfqs.id"), unique=True)
    status: Mapped[QuotationStatus] = mapped_column(
        enum_type(QuotationStatus, "status"), server_default=QuotationStatus.DRAFT, index=True
    )
    currency: Mapped[str] = mapped_column(String(3))
    subtotal: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    valid_until: Mapped[date] = mapped_column(Date)
    terms: Mapped[str] = mapped_column(Text)

    rfq: Mapped[Rfq] = relationship()

    @property
    def customer(self) -> Customer | None:
        return self.rfq.customer

    items: Mapped[list["QuotationItem"]] = relationship(order_by="QuotationItem.line_number")


class QuotationItem(IdMixin, Base):
    """SKU, name, unit and price are copied at quote time, so a later catalogue
    change cannot alter an issued quotation."""

    __tablename__ = "quotation_items"
    __table_args__ = (
        UniqueConstraint("quotation_id", "line_number"),
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("line_total = quantity * unit_price", name="line_total_adds_up"),
    )

    quotation_id: Mapped[int] = mapped_column(ForeignKey("quotations.id", ondelete="CASCADE"))
    line_number: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    sku: Mapped[str] = mapped_column(String(40))
    product_name: Mapped[str] = mapped_column(String(200))
    unit: Mapped[str] = mapped_column(String(20))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    line_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
