import os
from collections.abc import Iterator
from pathlib import Path

# Set before the app is imported. Environment variables take priority over .env,
# so tests can never touch the development database or use the real API key. The
# Postgres host, port and credentials still come from .env.
TEST_API_KEY = "test-api-key-0123456789"
TEST_DATABASE = "salespilot_test"
os.environ.update(
    APP_ENV="test",
    API_KEY=TEST_API_KEY,
    POSTGRES_DB=TEST_DATABASE,
    # No test may reach a real provider; tests that need an LLM use FakeLLM.
    LLM_BASE_URL="http://llm.invalid/v1",
    LLM_API_KEY="",
)

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.database.seed import DEFAULT_CATALOGUE, load_catalogue, seed_products  # noqa: E402
from app.database.session import get_engine, get_session  # noqa: E402
from app.llm.client import get_llm_client  # noqa: E402
from app.main import app  # noqa: E402
from app.services.callbacks import get_decision_notifier  # noqa: E402

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


class StubSession:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    def execute(self, _statement):
        if self.error:
            raise self.error
        return self

    def scalar_one(self) -> str:
        return "17.0"


class FakeLLM:
    """Returns scripted replies in order; an exception in the script is raised."""

    model = "fake-model"

    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.calls.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def client() -> Iterator[TestClient]:
    app.dependency_overrides[get_session] = lambda: StubSession()
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"X-API-Key": TEST_API_KEY}


@pytest.fixture(scope="session")
def database() -> None:
    """A throwaway database, rebuilt from the migrations once per test session."""
    settings = get_settings()
    assert settings.postgres_db == TEST_DATABASE, "refusing to drop a non-test database"

    admin = create_engine(settings.database_url.set(database="postgres"))
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DATABASE}" WITH (FORCE)'))
            connection.execute(text(f'CREATE DATABASE "{TEST_DATABASE}"'))
    except OperationalError as error:
        pytest.fail(
            f"Postgres is unreachable; start it with `docker compose up -d postgres`.\n{error}",
            pytrace=False,
        )
    finally:
        admin.dispose()

    command.upgrade(Config(str(ALEMBIC_INI)), "head")


@pytest.fixture
def db_session(database) -> Iterator[Session]:
    """A real session whose work is rolled back, so tests cannot affect each other."""
    with get_engine().connect() as connection:
        transaction = connection.begin()
        session = Session(connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


@pytest.fixture
def seeded_catalogue(db_session) -> None:
    seed_products(db_session, load_catalogue(DEFAULT_CATALOGUE))


@pytest.fixture
def announcements() -> list[tuple[str, int, str]]:
    """Decision callbacks the backend would have made: (url, approval id, status)."""
    return []


@pytest.fixture
def db_client(db_session, auth_headers, llm, announcements) -> Iterator[TestClient]:
    """An authenticated client whose requests run inside the test's transaction."""
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_llm_client] = lambda: llm
    app.dependency_overrides[get_decision_notifier] = lambda: (
        lambda *call: announcements.append(call)
    )
    yield TestClient(app, headers=auth_headers)
    app.dependency_overrides.clear()
