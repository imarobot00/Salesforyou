import json

import httpx2
import pytest

from app.llm.client import LLMError, LLMRequestError, LLMUnavailableError, OpenAICompatibleClient

MESSAGES = [{"role": "user", "content": "hello"}]


def completion(content: str = "{}") -> httpx2.Response:
    return httpx2.Response(200, json={"choices": [{"message": {"content": content}}]})


def make_client(*responses: httpx2.Response | Exception, **options):
    """A client whose transport plays back the given responses and records requests."""
    script = list(responses)
    requests: list[httpx2.Request] = []
    delays: list[float] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        response = script.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    client = OpenAICompatibleClient(
        base_url="https://llm.test/openai/v1",
        api_key="secret-key",
        model="test-model",
        transport=httpx2.MockTransport(handler),
        sleep=delays.append,
        **options,
    )
    return client, requests, delays


def test_sends_a_deterministic_json_mode_request_and_returns_the_content():
    client, requests, _ = make_client(completion('{"ok": true}'))

    assert client.complete(MESSAGES) == '{"ok": true}'

    [request] = requests
    assert str(request.url) == "https://llm.test/openai/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer secret-key"
    assert json.loads(request.content) == {
        "model": "test-model",
        "messages": MESSAGES,
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }


def test_json_mode_can_be_turned_off_for_providers_without_it():
    client, requests, _ = make_client(completion(), json_mode=False)

    client.complete(MESSAGES)

    assert "response_format" not in json.loads(requests[0].content)


def test_a_rate_limit_is_retried_after_the_delay_the_provider_asks_for():
    client, requests, delays = make_client(
        httpx2.Response(429, headers={"retry-after": "7"}), completion("done")
    )

    assert client.complete(MESSAGES) == "done"
    assert len(requests) == 2
    assert delays == [7.0]


def test_network_and_server_errors_are_retried_with_growing_delays():
    client, requests, delays = make_client(
        httpx2.ConnectError("connection refused"), httpx2.Response(503), completion("done")
    )

    assert client.complete(MESSAGES) == "done"
    assert len(requests) == 3
    assert delays == [1.0, 2.0]


def test_gives_up_after_the_configured_number_of_retries():
    client, requests, _ = make_client(*[httpx2.Response(503)] * 3, max_retries=2)

    with pytest.raises(LLMUnavailableError, match="after 3 attempts"):
        client.complete(MESSAGES)
    assert len(requests) == 3


def test_a_rejected_request_is_not_retried():
    client, requests, delays = make_client(httpx2.Response(401, text="Invalid API Key"))

    with pytest.raises(LLMRequestError, match="HTTP 401: Invalid API Key"):
        client.complete(MESSAGES)
    assert len(requests) == 1
    assert delays == []


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(200, text="not json"),
        httpx2.Response(200, json={"choices": []}),
        httpx2.Response(200, json={"choices": [{"message": {"content": None}}]}),
    ],
)
def test_a_malformed_success_response_is_an_error(response):
    client, _, _ = make_client(response)

    with pytest.raises(LLMError):
        client.complete(MESSAGES)
