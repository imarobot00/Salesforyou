from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database.session import get_session
from app.models.enums import LeadPriority
from app.schemas.lead import LeadSummary
from app.services import lead as lead_service

router = APIRouter(prefix="/leads", tags=["leads"])


@router.get("")
def list_leads(
    session: Annotated[Session, Depends(get_session)],
    priority: LeadPriority | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[LeadSummary]:
    """Scored leads, highest score first, optionally of one priority."""
    return lead_service.list_leads(session, priority=priority, limit=limit)
