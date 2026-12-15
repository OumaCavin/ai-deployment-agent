"""Tests for the choice of the advisory language model.

Every provider speaks its own protocol, so the agent implements the request
of each one it names: the address of the call, the header that carries the
key, the body it sends and the place the answer is read from.
"""

from __future__ import annotations

import json

import httpx
import pytest

from deploy_agent.config import LLM_PROVIDERS, LLMSettings, Settings, llm_settings
from deploy_agent.errors import ConfigurationError
from deploy_agent.integrations.llm import LLMClient


def _client(handler, settings) -> LLMClient:
    """Return a client that answers with the given handler."""
    transport = httpx.MockTransport(handler)
    return LLMClient(settings, client=httpx.Client(transport=transport))


def _capture(answer: dict):
    """Return a handler that records the request and answers with an object."""
    captured: dict = {}

    def handler(request):
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=answer)

    handler.captured = captured
    return handler


def test_the_openai_request_carries_the_key_as_a_bearer_token():
    """OpenAI reads the key from the authorization header."""
    handler = _capture({"choices": [{"message": {"content": "{\"status\": \"ok\"}"}}]})
    settings = LLMSettings(provider="openai", api_key="secret", model="gpt-4o-mini")

    answer = _client(handler, settings).complete_json("system", {"a": 1}, "instruction")

    assert answer == {"status": "ok"}
    assert handler.captured["url"] == "https://api.openai.com/v1/chat/completions"
    assert handler.captured["headers"]["authorization"] == "Bearer secret"
    assert handler.captured["body"]["model"] == "gpt-4o-mini"
    assert handler.captured["body"]["messages"][0]["role"] == "system"


def test_the_anthropic_request_carries_the_key_in_its_own_header():
    """Anthropic reads the key from x-api-key and the version from its header."""
    handler = _capture(
        {"content": [{"type": "text", "text": "{\"status\": \"ok\"}"}]}
    )
    settings = LLMSettings(provider="anthropic", api_key="secret", model="claude-sonnet-4-5")

    answer = _client(handler, settings).complete_json("system", {"a": 1}, "instruction")

    assert answer == {"status": "ok"}
    assert handler.captured["url"] == "https://api.anthropic.com/v1/messages"
    assert handler.captured["headers"]["x-api-key"] == "secret"
    assert handler.captured["headers"]["anthropic-version"] == "2023-06-01"
    # The system prompt is a field of the body and not a message.
    assert handler.captured["body"]["system"] == "system"
    assert handler.captured["body"]["messages"][0]["role"] == "user"


def test_the_azure_request_names_the_deployment_in_the_path():
    """Azure OpenAI serves the protocol with three differences."""
    handler = _capture({"choices": [{"message": {"content": "{\"status\": \"ok\"}"}}]})
    settings = LLMSettings(
        provider="azure",
        api_key="secret",
        model="gpt-4.1",
        deployment="gpt-4.1",
        base_url="https://example.openai.azure.com",
        api_version="2025-01-01-preview",
    )

    answer = _client(handler, settings).complete_json("system", {"a": 1}, "instruction")

    assert answer == {"status": "ok"}
    assert (
        "/openai/deployments/gpt-4.1/chat/completions" in handler.captured["url"]
    )
    assert "api-version=2025-01-01-preview" in handler.captured["url"]
    assert handler.captured["headers"]["api-key"] == "secret"


def test_the_gemini_request_names_the_model_and_the_key():
    """Gemini reads the key from x-goog-api-key and the model from the path."""
    handler = _capture(
        {"candidates": [{"content": {"parts": [{"text": "{\"status\": \"ok\"}"}]}}]}
    )
    settings = LLMSettings(
        provider="gemini", api_key="secret", model="gemini-2.5-pro"
    )

    answer = _client(handler, settings).complete_json("system", {"a": 1}, "instruction")

    assert answer == {"status": "ok"}
    assert (
        "generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:generateContent"
        in handler.captured["url"]
    )
    assert handler.captured["headers"]["x-goog-api-key"] == "secret"
    assert handler.captured["body"]["systemInstruction"]["parts"][0]["text"] == "system"
    assert handler.captured["body"]["contents"][0]["role"] == "user"


def test_the_ollama_request_needs_no_key():
    """A model that runs on the machine is called without a credential."""
    handler = _capture({"message": {"content": "{\"status\": \"ok\"}"}})
    settings = LLMSettings(provider="ollama", model="llama3.2")
    client = _client(handler, settings)

    answer = client.complete_json("system", {"a": 1}, "instruction")

    assert client.available is True
    assert answer == {"status": "ok"}
    assert handler.captured["url"] == "http://localhost:11434/api/chat"
    assert handler.captured["body"]["model"] == "llama3.2"
    assert handler.captured["body"]["stream"] is False


@pytest.mark.parametrize(
    "base_url, provider",
    [
        ("https://example.openai.azure.com", "azure"),
        ("https://api.anthropic.com", "anthropic"),
        ("https://generativelanguage.googleapis.com", "gemini"),
        ("http://localhost:11434", "ollama"),
    ],
)
def test_the_provider_is_read_from_the_endpoint(base_url, provider):
    """An operator who sets the endpoint gets the protocol of it."""
    settings = llm_settings({"LLM_BASE_URL": base_url, "LLM_API_KEY": "secret"})

    assert settings.provider == provider


def test_a_key_without_an_endpoint_is_an_openai_endpoint():
    """The key of OpenAI is the one the agent reads by default."""
    settings = llm_settings({"LLM_API_KEY": "secret"})

    assert settings.provider == "openai"


def test_a_machine_without_a_key_has_no_model():
    """Nothing to call means the model is switched off."""
    settings = llm_settings({})

    assert settings.provider == "disabled"


def test_a_provider_the_agent_does_not_implement_is_refused():
    """Every provider speaks its own protocol, so a name must be known."""
    with pytest.raises(ConfigurationError):
        llm_settings({"LLM_PROVIDER": "llama-cpp"})


def test_every_provider_of_the_list_is_known():
    """The list of the providers and the code agree."""
    assert LLM_PROVIDERS == ("azure", "openai", "anthropic", "gemini", "ollama", "disabled")
    for provider in LLM_PROVIDERS:
        settings = Settings.from_env({"LLM_PROVIDER": provider})
        assert settings.llm.provider == provider
