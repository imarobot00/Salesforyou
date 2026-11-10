import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.database.session import get_session
from app.main import app
from tests.conftest import StubSession

STATUS_URL = "/api/v1/system/status"


def test_liveness_needs_no_api_key(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong-key"}, {"X-API-Key": ""}])
def test_protected_route_rejects_missing_or_wrong_key(client, headers):
    response = client.get(STATUS_URL, headers=headers)

    assert response.status_code == 401


def test_protected_route_accepts_valid_key(client, auth_headers):
    response = client.get(STATUS_URL, headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["environment"] == "test"


def test_readiness_returns_503_when_database_is_down(client):
    error = OperationalError("SELECT 1", {}, Exception("connection refused"))
    app.dependency_overrides[get_session] = lambda: StubSession(error=error)

    response = client.get("/health/ready")

    assert response.status_code == 503


def test_settings_reject_a_short_api_key():
    with pytest.raises(ValidationError):
        Settings(api_key="too-short")
