import logging
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Protocol

import httpx2

from app.core.config import get_settings

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}
MAX_RETRY_DELAY_SECONDS = 30.0

Message = dict[str, str]


class LLMError(Exception):
    """The provider did not return a usable completion."""


class LLMUnavailableError(LLMError):
    """Network errors, rate limits or server errors persisted through every retry."""


class LLMRequestError(LLMError):
    """The provider rejected the request; retrying the same request will not help."""


class LLMClient(Protocol):
    model: str

    def complete(self, messages: list[Message]) -> str: ...


class OpenAICompatibleClient:
    """Minimal client for the chat completions API that Groq, Gemini, OpenRouter
    and Ollama all expose."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout: float = 30,
        max_retries: int = 2,
        json_mode: bool = True,
        transport: httpx2.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model = model
        self._max_retries = max_retries
        self._json_mode = json_mode
        self._sleep = sleep
        self._http = httpx2.Client(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            timeout=timeout,
            transport=transport,
        )

    def complete(self, messages: list[Message]) -> str:
        body: dict[str, object] = {"model": self.model, "messages": messages, "temperature": 0}
        if self._json_mode:
            body["response_format"] = {"type": "json_object"}

        attempts = self._max_retries + 1
        for attempt in range(attempts):
            retry_after = None
            try:
                response = self._http.post("chat/completions", json=body)
            except httpx2.TransportError as error:
                failure = f"{type(error).__name__}: {error}"
            else:
                if response.is_success:
                    return _content(response)
                failure = f"HTTP {response.status_code}: {response.text[:300]}"
                if response.status_code not in RETRYABLE_STATUS_CODES:
                    raise LLMRequestError(f"LLM provider rejected the request ({failure})")
                retry_after = _retry_after_seconds(response)

            if attempt + 1 < attempts:
                delay = min(
                    retry_after if retry_after is not None else 2.0**attempt,
                    MAX_RETRY_DELAY_SECONDS,
                )
                logger.warning(
                    "LLM call failed (%s); retry %d of %d in %.1fs",
                    failure,
                    attempt + 1,
                    self._max_retries,
                    delay,
                )
                self._sleep(delay)

        raise LLMUnavailableError(f"LLM provider failed after {attempts} attempts ({failure})")


def _content(response: httpx2.Response) -> str:
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (ValueError, LookupError, TypeError) as error:
        raise LLMError(f"Unexpected LLM response shape: {response.text[:300]}") from error
    if not isinstance(content, str):
        raise LLMError(f"LLM response has no text content: {response.text[:300]}")
    return content


def _retry_after_seconds(response: httpx2.Response) -> float | None:
    try:
        return max(float(response.headers["retry-after"]), 0.0)
    except (KeyError, ValueError):
        return None


def build_llm_client(model: str | None = None) -> LLMClient:
    """A client for the configured provider, optionally for another of its models."""
    settings = get_settings()
    api_key = settings.llm_api_key.get_secret_value() if settings.llm_api_key else None
    return OpenAICompatibleClient(
        base_url=settings.llm_base_url,
        api_key=api_key,
        model=model or settings.llm_model,
        timeout=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
        json_mode=settings.llm_json_mode,
    )


@lru_cache
def get_llm_client() -> LLMClient:
    return build_llm_client()
