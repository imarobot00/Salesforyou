from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.enums import LeadPriority, RfqStatus
from app.schemas.rfq import CustomerOut


class LeadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    rfq_id: int
    score: int
    priority: LeadPriority
    # Points, maximum and detail for each scoring factor.
    factors: dict[str, dict[str, Any]]
    explanation: str
    next_action: str
    updated_at: datetime


class LeadSummary(LeadOut):
    customer: CustomerOut | None
    rfq_status: RfqStatus
