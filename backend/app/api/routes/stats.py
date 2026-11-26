from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.session import get_session
from app.schemas.stats import OverviewStats
from app.services import stats as stats_service

router = APIRouter(prefix="/stats", tags=["stats"])


@router.get("/overview")
def overview(
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> OverviewStats:
    """Counts of RFQs, quotations, leads, approvals and reminders, and an estimate
    of the time saved. The estimate rests on `MANUAL_MINUTES_PER_RFQ`."""
    return OverviewStats(
        **stats_service.overview(session, manual_minutes_per_rfq=settings.manual_minutes_per_rfq)
    )
