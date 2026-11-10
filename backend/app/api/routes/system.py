from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import __version__
from app.core.config import Settings, get_settings
from app.database.session import get_session

router = APIRouter(prefix="/system", tags=["system"])


class SystemStatus(BaseModel):
    version: str
    environment: str
    database_version: str


@router.get("/status")
def system_status(
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SystemStatus:
    database_version = session.execute(text("SHOW server_version")).scalar_one()
    return SystemStatus(
        version=__version__,
        environment=settings.app_env,
        database_version=database_version,
    )
