import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import __version__
from app.api.router import api_router
from app.api.routes import health
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database.session import get_engine
from app.evaluation import store

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    try:
        with Session(get_engine()) as session:
            interrupted = store.fail_interrupted_runs(session, now=get_settings().now())
        if interrupted:
            logger.warning("Marked %d interrupted evaluation run(s) as failed", interrupted)
    except SQLAlchemyError:
        logger.exception("Could not check for interrupted evaluation runs")
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(title="SalesPilot AI", version=__version__, lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(api_router)
    return app


app = create_app()
