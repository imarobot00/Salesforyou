from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, Computed, Index, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin, enum_type
from app.models.enums import ProductCategory


class Product(IdMixin, TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("sku = upper(sku)", name="sku_uppercase"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("stock_quantity >= 0", name="stock_quantity_non_negative"),
        Index(
            "ix_products_search_text_trgm",
            "search_text",
            postgresql_using="gin",
            postgresql_ops={"search_text": "gin_trgm_ops"},
        ),
    )

    sku: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    brand: Mapped[str] = mapped_column(String(100))
    category: Mapped[ProductCategory] = mapped_column(
        enum_type(ProductCategory, "category"), index=True
    )
    description: Mapped[str] = mapped_column(Text)
    specifications: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    unit: Mapped[str] = mapped_column(String(20), server_default="each")
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    stock_quantity: Mapped[int] = mapped_column(Integer, server_default="0")
    # False means discontinued: still findable, so the system can say "unavailable"
    # instead of "unknown", but never quotable.
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    # What fuzzy search runs against; maintained by Postgres so it cannot drift.
    search_text: Mapped[str] = mapped_column(Text, Computed("brand || ' ' || name", persisted=True))
