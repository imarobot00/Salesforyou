from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, IdMixin, TimestampMixin, enum_type
from app.models.catalogue import Product
from app.models.customer import Customer
from app.models.enums import ItemIssue, MatchStatus, RfqSource, RfqStatus


class Rfq(IdMixin, TimestampMixin, Base):
    __tablename__ = "rfqs"
    __table_args__ = (Index("ix_rfqs_content_hash_created_at", "content_hash", "created_at"),)

    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), index=True)
    source: Mapped[RfqSource] = mapped_column(enum_type(RfqSource, "source"))
    raw_text: Mapped[str] = mapped_column(Text)
    status: Mapped[RfqStatus] = mapped_column(
        enum_type(RfqStatus, "status"), server_default=RfqStatus.RECEIVED, index=True
    )
    # Supplied by the caller; makes a retried delivery of the same request a no-op.
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    # SHA-256 of the normalised text; finds the same enquiry submitted twice.
    content_hash: Mapped[str] = mapped_column(String(64))
    duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("rfqs.id"))

    customer: Mapped[Customer | None] = relationship()
    items: Mapped[list["RfqItem"]] = relationship(
        order_by="RfqItem.line_number", back_populates="rfq"
    )
    extractions: Mapped[list["RfqExtraction"]] = relationship(order_by="RfqExtraction.id")

    @property
    def extraction(self) -> "RfqExtraction | None":
        return self.extractions[-1] if self.extractions else None

    @property
    def blockers(self) -> list[str]:
        """Everything that stands between this RFQ and a quotation."""
        if self.extraction is None:
            return ["not_extracted"]
        return [
            *self.extraction.missing_fields,
            *(
                f"items[{item.line_number}].{item.issue}"
                for item in self.items
                # A missing quantity is already listed among the missing fields.
                if item.issue and item.issue != ItemIssue.MISSING_QUANTITY
            ),
        ]

    @property
    def quotation_exists(self) -> bool:
        return self.status == RfqStatus.QUOTED

    @property
    def quotable(self) -> bool:
        extracted = self.status in (RfqStatus.PROCESSED, RfqStatus.NEEDS_CLARIFICATION)
        return extracted and not self.blockers


class RfqExtraction(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "rfq_extractions"
    __table_args__ = (
        CheckConstraint("latency_ms >= 0", name="latency_non_negative"),
        CheckConstraint("attempts >= 1", name="attempts_positive"),
    )

    rfq_id: Mapped[int] = mapped_column(ForeignKey("rfqs.id", ondelete="CASCADE"), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    missing_fields: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    # Customer details the LLM returned that were discarded, and why.
    rejected_fields: Mapped[list[dict[str, str]]] = mapped_column(JSONB, server_default="[]")
    # LLM calls needed to get valid output; 1 means it was valid first time.
    attempts: Mapped[int] = mapped_column(Integer, server_default="1")
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(50))
    latency_ms: Mapped[int] = mapped_column(Integer)


class RfqItem(IdMixin, TimestampMixin, Base):
    __tablename__ = "rfq_items"
    __table_args__ = (
        UniqueConstraint("rfq_id", "line_number"),
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "(match_status = 'matched') = (matched_product_id IS NOT NULL)",
            name="matched_has_product",
        ),
    )

    rfq_id: Mapped[int] = mapped_column(ForeignKey("rfqs.id", ondelete="CASCADE"))
    line_number: Mapped[int] = mapped_column(Integer)
    requested_name: Mapped[str] = mapped_column(String(300))
    # NULL when the customer did not state a quantity; it is never guessed.
    quantity: Mapped[int | None] = mapped_column(Integer)
    requested_specs: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    match_status: Mapped[MatchStatus] = mapped_column(
        enum_type(MatchStatus, "match_status"), server_default=MatchStatus.PENDING
    )
    matched_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")

    rfq: Mapped[Rfq] = relationship(back_populates="items")
    matched_product: Mapped[Product | None] = relationship()

    @property
    def issue(self) -> ItemIssue | None:
        if self.match_status == MatchStatus.PENDING:
            return ItemIssue.NOT_MATCHED
        if self.match_status == MatchStatus.NOT_FOUND:
            return ItemIssue.NOT_FOUND
        if self.match_status == MatchStatus.AMBIGUOUS:
            return ItemIssue.AMBIGUOUS
        product = self.matched_product
        if not product.is_active:
            return ItemIssue.DISCONTINUED
        if self.quantity is None:
            return ItemIssue.MISSING_QUANTITY
        if product.stock_quantity == 0:
            return ItemIssue.OUT_OF_STOCK
        # Lines of the same RFQ that ask for the same product share its stock.
        requested = sum(
            item.quantity or 0 for item in self.rfq.items if item.matched_product is product
        )
        if product.stock_quantity < requested:
            return ItemIssue.INSUFFICIENT_STOCK
        return None
