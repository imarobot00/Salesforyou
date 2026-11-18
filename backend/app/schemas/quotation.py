from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from app.models.enums import QuotationStatus
from app.schemas.rfq import CustomerOut


class QuotationItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    line_number: int
    sku: str
    product_name: str
    unit: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class QuotationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    quotation_number: str
    rfq_id: int
    status: QuotationStatus
    customer: CustomerOut | None
    items: list[QuotationItemOut]
    currency: str
    subtotal: Decimal
    tax_rate: Decimal
    tax_amount: Decimal
    total: Decimal
    valid_until: date
    terms: str
    created_at: datetime
