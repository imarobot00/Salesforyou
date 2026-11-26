"""The dashboard's only route to data: the backend API. It never reads the database."""

import os
from typing import Any

import httpx

API_URL = os.environ.get("SALESPILOT_API_URL", "http://localhost:8000")
API_KEY = os.environ.get("SALESPILOT_API_KEY", "")


class ApiError(Exception):
    """The backend was unreachable or refused the request; the message is fit to show."""


def get(path: str, **params: Any) -> Any:
    """A filter given as None is left out of the request."""
    given = {name: value for name, value in params.items() if value is not None}
    return _request("GET", path, params=given)


def post(path: str, body: dict[str, Any] | None = None) -> Any:
    return _request("POST", path, json=body)


def _request(method: str, path: str, **options: Any) -> Any:
    try:
        response = httpx.request(
            method,
            f"{API_URL}/api/v1{path}",
            headers={"X-API-Key": API_KEY},
            timeout=60,
            **options,
        )
    except httpx.HTTPError as error:
        raise ApiError(f"The backend is unreachable at {API_URL}: {error}") from error

    if response.status_code in (401, 403):
        raise ApiError(
            "The backend rejected the dashboard's API key. "
            "Check that SALESPILOT_API_KEY matches the backend's API_KEY."
        )
    if response.is_error:
        try:
            detail = response.json()["detail"]
        except (ValueError, KeyError):
            detail = response.text
        raise ApiError(f"{detail} (HTTP {response.status_code})")
    return response.json()
