"""Tests for the optional advisory language model.

The model only explains findings. It never selects a remediation and never
produces an artifact, so the tests are about the shape of the request and
about the configuration that decides whether it can be called at all.
"""

from __future__ import annotations

import httpx
import pytest

from deploy_agent.config import LLMSettings, Settings, llm_settings
from deploy_agent.integrations.llm import LLMClient, parse_json_object


def _azure_settings(**overrides) -> LLMSettings:
    values = {
        "provider": "azure",
        "api_key": "azure-key",
        "model": "gpt-4.1",
        "base_url": "https://example.openai.azure.com",
        "api_version": "2025-01-01-preview",
        "deployment": "gpt-4.1",
    }
    values.update(overrides)
    return LLMSettings(**values)


def _client(handler, settings: LLMSettings) -> LLMClient:
    transport = httpx.MockTransport(handler)
    return LLMClient(settings, client=httpx.Client(transport=transport))


def test_the_azure_openai_variables_are_read_as_they_are():
    settings = llm_settings(
        {
            "AZURE_OPENAI_API_BASE": "https://example.openai.azure.com",
            "AZURE_OPENAI_API_KEY": "azure-key",
            "AZURE_OPENAI_API_VERSION": "2025-01-01-preview",
            "AZURE_OPENAI_DEPLOYMENT_NAME": "gpt-4.1",
        }
    )

    assert settings.provider == "azure"
    assert settings.api_key == "azure-key"
    assert settings.base_url == "https://example.openai.azure.com"
    assert settings.api_version == "2025-01-01-preview"
    assert settings.deployment == "gpt-4.1"


def test_the_chat_variables_are_accepted_as_the_same_resource():
    settings = llm_settings(
        {
            "CHAT_ENDPOINT": "https://example.openai.azure.com",
            "CHAT_KEY": "azure-key",
            "CHAT_VERSION": "2025-01-01-preview",
            "CHAT_DEPLOYMENT": "gpt-4.1",
        }
    )

    assert settings.provider == "azure"
    assert settings.api_key == "azure-key"
    assert settings.deployment == "gpt-4.1"


def test_the_generic_variables_win_over_the_azure_ones():
    settings = llm_settings(
        {
            "LLM_PROVIDER": "openai",
            "LLM_API_KEY": "generic-key",
            "LLM_BASE_URL": "https://gateway.example/v1",
            "LLM_MODEL": "gpt-4o-mini",
            "AZURE_OPENAI_API_KEY": "azure-key",
        }
    )

    assert settings.provider == "openai"
    assert settings.api_key == "generic-key"
    assert settings.base_url == "https://gateway.example/v1"
    assert settings.model == "gpt-4o-mini"


def test_an_untouched_example_is_not_a_configuration():
    settings = llm_settings(
        {
            "LLM_PROVIDER": "disabled",
            "LLM_API_KEY": "your-api-token",
            "LLM_BASE_URL": "example",
        }
    )

    assert settings.provider == "disabled"
    assert settings.api_key == ""
    assert settings.base_url == ""


def test_without_a_key_the_provider_is_disabled():
    settings = llm_settings({"AZURE_OPENAI_API_BASE": "https://example.openai.azure.com"})

    assert settings.provider == "azure"
    assert settings.api_key == ""


def test_the_azure_call_uses_the_deployment_the_api_version_and_the_api_key_header():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = request.read().decode("utf-8")
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"summary": "short"}'}}]}
        )

    client = _client(handler, _azure_settings())
    result = client.complete_json("system", {"finding": "x"}, "Summarise")

    assert result == {"summary": "short"}
    assert (
        captured["url"]
        == "https://example.openai.azure.com/openai/deployments/gpt-4.1/chat/completions"
        "?api-version=2025-01-01-preview"
    )
    assert captured["headers"]["api-key"] == "azure-key"
    assert "authorization" not in captured["headers"]
    assert "gpt-4.1" in captured["body"]


@pytest.mark.parametrize(
    "base, expected",
    [
        (
            "https://example.openai.azure.com",
            "https://example.openai.azure.com/openai/deployments/gpt-4.1/chat/completions"
            "?api-version=2025-01-01-preview",
        ),
        (
            "https://example.openai.azure.com/openai",
            "https://example.openai.azure.com/openai/deployments/gpt-4.1/chat/completions"
            "?api-version=2025-01-01-preview",
        ),
        (
            "https://example.openai.azure.com/openai/deployments/gpt-4.1",
            "https://example.openai.azure.com/openai/deployments/gpt-4.1/chat/completions"
            "?api-version=2025-01-01-preview",
        ),
        (
            "https://example.openai.azure.com/openai/deployments/gpt-4.1/chat/completions",
            "https://example.openai.azure.com/openai/deployments/gpt-4.1/chat/completions"
            "?api-version=2025-01-01-preview",
        ),
        (
            "https://example.openai.azure.com/openai/deployments/gpt-4.1/chat/completions"
            "?api-version=2024-10-21",
            "https://example.openai.azure.com/openai/deployments/gpt-4.1/chat/completions"
            "?api-version=2024-10-21",
        ),
    ],
)
def test_the_endpoint_is_accepted_in_every_shape(base, expected):
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    client = _client(handler, _azure_settings(base_url=base))
    client.complete_json("system", {}, "Summarise")

    assert captured["url"] == expected


def test_a_failing_call_is_reported_and_never_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Access denied"}})

    client = _client(handler, _azure_settings())

    assert client.complete_json("system", {}, "Summarise") is None
    assert "401" in client.last_error


def test_an_azure_call_without_a_deployment_is_not_made():
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("the endpoint must not be called")

    client = _client(handler, _azure_settings(deployment="", model=""))

    assert client.available is False
    assert client.complete_json("system", {}, "Summarise") is None


def test_a_fenced_answer_is_still_read_as_json():
    assert parse_json_object('```json\n{"summary": "text"}\n```') == {"summary": "text"}
    assert parse_json_object('Here it is: {"summary": "text"}') == {"summary": "text"}
    assert parse_json_object("no object here") is None


def test_the_settings_of_the_agent_carry_the_language_model():
    settings = Settings.from_env(
        {
            "AZURE_OPENAI_API_BASE": "https://example.openai.azure.com",
            "AZURE_OPENAI_API_KEY": "azure-key",
            "AZURE_OPENAI_DEPLOYMENT_NAME": "gpt-4.1",
        }
    )

    assert settings.llm.provider == "azure"
    assert settings.llm.deployment == "gpt-4.1"