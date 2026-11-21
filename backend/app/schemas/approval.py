from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import (
    ApprovalEntity,
    ApprovalStatus,
    FollowUpStatus,
    MessageChannel,
    QuotationStatus,
)
from app.schemas.rfq import CustomerOut


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Literal["approve", "reject"]
    # Who decided. There are no user accounts; this is recorded as given.
    reviewer: str = Field(min_length=1, max_length=100)
    comment: str | None = Field(default=None, min_length=1, max_length=2000)
    # Optional replacements for the proposed text when approving.
    subject: str | None = Field(default=None, min_length=1, max_length=300)
    body: str | None = Field(default=None, min_length=1, max_length=20_000)

    @model_validator(mode="after")
    def rejection_needs_a_reason_and_no_edits(self) -> "DecisionIn":
        if self.decision == "reject":
            if not self.comment:
                raise ValueError("a rejection needs a comment giving the reason")
            if self.subject is not None or self.body is not None:
                raise ValueError("a rejection cannot include edits")
        return self


class ApprovalRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The resume URL of the n8n execution that will wait for the decision.
    callback_url: str | None = Field(default=None, max_length=2000)


class OutcomeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["accepted", "declined"]


class ApprovalOut(BaseModel):
    id: int
    entity_type: ApprovalEntity
    entity_id: int
    status: ApprovalStatus
    # The proposed message, and the message as authorised (differs when edited).
    original_payload: dict[str, Any]
    final_payload: dict[str, Any] | None
    reviewer: str | None
    comment: str | None
    created_at: datetime
    decided_at: datetime | None
    sent: bool
    # What the reviewer needs alongside the message, such as the quotation text.
    context: dict[str, Any]


class OutboundMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    approval_id: int
    channel: MessageChannel
    recipient: str
    subject: str
    body: str
    sent_at: datetime


class FollowUpOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    quotation_id: int
    sequence: int
    due_at: datetime
    status: FollowUpStatus
    draft: str | None


class FollowUpDetail(FollowUpOut):
    """A reminder with the quotation it belongs to."""

    quotation_number: str
    quotation_status: QuotationStatus
    valid_until: date
    customer: CustomerOut | None
