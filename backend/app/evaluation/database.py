"""The evaluation database: a copy of the schema holding only the seed catalogue.

Evaluation cases run through the real services, which write RFQs and
quotations. Running them here keeps those writes away from real data and pins
the catalogue to the file the ground truth was written against.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import URL, Engine, create_engine, delete, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.database.seed import seed_products
from app.models import Product
from app.schemas.product import ProductSeed

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def eval_database_url() -> URL:
    settings = get_settings()
    if settings.eval_database == settings.postgres_db:
        raise ValueError("EVAL_DATABASE must not be the application database")
    return settings.database_url.set(database=settings.eval_database)


@lru_cache
def eval_engine() -> Engine:
    return create_engine(eval_database_url(), pool_pre_ping=True)


def prepare_eval_database(catalogue: list[ProductSeed]) -> None:
    """Create the database if needed, bring its schema up to date and make its
    catalogue exactly the given products."""
    settings = get_settings()
    url = eval_database_url()

    admin = create_engine(settings.database_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    with admin.connect() as connection:
        exists = connection.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
        )
        if not exists:
            # The name is validated in the settings; it cannot be a bound parameter.
            connection.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()

    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = url
    command.upgrade(config, "head")

    with Session(eval_engine()) as session:
        session.execute(delete(Product).where(Product.sku.not_in([p.sku for p in catalogue])))
        seed_products(session, catalogue)
        session.commit()


@contextmanager
def case_session() -> Iterator[Session]:
    """A session whose work is rolled back, so no case can affect another."""
    with eval_engine().connect() as connection:
        transaction = connection.begin()
        session = Session(connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()
