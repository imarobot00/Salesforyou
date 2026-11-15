"""The structure the LLM must return for an RFQ. Nothing here is trusted until it
has been validated against these models and checked against the source text."""

from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, field_validator

SpecificationValue = str | int | float | bool


class PurchaseIntent(StrEnum):
    ORDER = "order"
    QUOTE = "quote"
    ENQUIRY = "enquiry"
    OTHER = "other"


class Urgency(StrEnum):
    URGENT = "urgent"
    NORMAL = "normal"


class ExtractedCustomer(BaseModel):
    # Limits match the customers table.
    name: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    location: str | None = Field(default=None, max_length=200)

    @field_validator("*", mode="before")
    @classmethod
    def blank_is_missing(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip() or None
        return value


class ExtractedItem(BaseModel):
    requested_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]
    # None when the customer did not state a quantity.
    quantity: int | None = Field(default=None, gt=0, le=1_000_000)
    specifications: dict[str, SpecificationValue] = {}

    @field_validator("specifications", mode="before")
    @classmethod
    def drop_empty_specifications(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if item not in (None, "")}
        return value


class ExtractedRfq(BaseModel):
    customer: ExtractedCustomer = ExtractedCustomer()
    items: list[ExtractedItem] = Field(max_length=50)
    intent: PurchaseIntent
    urgency: Urgency = Urgency.NORMAL
    needed_by: str | None = None
    discount_requested: bool = False
