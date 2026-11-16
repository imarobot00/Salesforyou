from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import ItemIssue, MatchStatus, RfqSource, RfqStatus
from app.schemas.extraction import ExtractedRfq


class RfqCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source: RfqSource
    text: str = Field(min_length=1, max_length=10_000)
    # Known from the channel (the email's From header or a form field), not from
    # the text, so the LLM never sees or produces them.
    sender_email: str | None = Field(
        default=None, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )
    sender_name: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("sender_email")
    @classmethod
    def lower_case_email(cls, value: str | None) -> str | None:
        return value.lower() if value else value

    @model_validator(mode="after")
    def name_needs_an_email(self) -> "RfqCreate":
        if self.sender_name and not self.sender_email:
            raise ValueError("sender_name requires sender_email")
        return self


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str | None
    company: str | None
    email: str | None
    phone: str | None
    location: str | None


class ProductRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sku: str
    name: str


class RfqItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    line_number: int
    requested_name: str
    quantity: int | None
    requested_specs: dict[str, Any]
    match_status: MatchStatus
    matched_product: ProductRef | None
    # Products to choose between when ambiguous; nearest stocked products when not found.
    candidates: list[dict[str, Any]]
    # Why this line cannot be quoted right now, or null if it can.
    issue: ItemIssue | None


class ExtractionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    payload: ExtractedRfq
    missing_fields: list[str]
    rejected_fields: list[dict[str, str]]
    model: str
    prompt_version: str
    attempts: int
    latency_ms: int


class RfqSummary(BaseModel):
    """One row of the RFQ list; `GET /rfqs/{id}` has the rest."""

    id: int
    source: RfqSource
    status: RfqStatus
    customer: CustomerOut | None
    requested_products: list[str]
    blockers: list[str]
    duplicate_of_id: int | None
    created_at: datetime


class RfqOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: RfqSource
    status: RfqStatus
    raw_text: str
    duplicate_of_id: int | None
    customer: CustomerOut | None
    extraction: ExtractionOut | None
    items: list[RfqItemOut]
    # Everything standing between this RFQ and a quotation.
    blockers: list[str]
    quotable: bool
    created_at: datetime
