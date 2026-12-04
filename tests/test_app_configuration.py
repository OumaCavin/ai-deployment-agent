"""Tests for the optional Azure App Configuration source.

The store is a configuration source, not a secret store of the agent: it
holds the same variables the agent reads from the environment, and a value
that is already in the environment always wins.
"""

from __future__ import annotations

import httpx

from deploy_agent.appconfig import (
    app_configuration_status,
    fetch_keys,
    load_app_configuration,
    parse_connection_string,
    sign_request,
)

CONNECTION_STRING = "Endpoint=https://example.azconfig.io;Id=test-id;Secret=c2VjcmV0"


def _response(status: int, payload: dict, url: str = "https://example.azconfig.io/kv"):
    """Return a response that carries the request it belongs to."""
    return httpx.Response(
        status, json=payload, request=httpx.Request("GET", url)
    )


def test_the_connection_string_is_split_into_its_parts():
    endpoint, identifier, secret = parse_connection_string(CONNECTION_STRING)

    assert endpoint == "https://example.azconfig.io"
    assert identifier == "test-id"
    assert secret == "c2VjcmV0"


def test_a_request_is_signed_with_the_scheme_of_the_data_plane():
    headers = sign_request(
        "GET",
        "https://example.azconfig.io/kv?api-version=2023-11-01",
        "",
        "https://example.azconfig.io",
        "test-id",
        "c2VjcmV0",
        "Dec, 04 2026 08:00:00.000000 GMT",
    )

    assert headers["x-ms-date"] == "Dec, 04 2026 08:00:00.000000 GMT"
    assert headers["x-ms-content-sha256"] == (
        "47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU="
    )
    assert headers["Authorization"] == (
        "HMAC-SHA256 Credential=test-id"
        "&SignedHeaders=x-ms-date;host;x-ms-content-sha256"
        "&Signature=WaV6oM6a/CzUyiLti7o7CtJo5pFz29n9jQfP3f6jY2g="
    )


def test_the_keys_of_the_store_are_read_and_signed():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("authorization", "")
        return _response(
            200, {"items": [{"key": "BITBUCKET_APP_PASSWORD", "value": "from-the-store"}]}
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    values = fetch_keys(
        "https://example.azconfig.io", "test-id", "c2VjcmV0", client=client
    )

    assert values == {"BITBUCKET_APP_PASSWORD": "from-the-store"}
    assert captured["url"] == (
        "https://example.azconfig.io/kv?api-version=2023-11-01"
    )
    assert captured["authorization"].startswith("HMAC-SHA256 Credential=test-id")


def test_the_pages_of_the_store_are_followed():
    def handler(request: httpx.Request) -> httpx.Response:
        if "page=2" in str(request.url):
            return httpx.Response(200, json={"items": [{"key": "SECOND", "value": "2"}]})
        return httpx.Response(
            200,
            json={
                "items": [{"key": "FIRST", "value": "1"}],
                "next_link": "https://example.azconfig.io/kv?api-version=2023-11-01&page=2",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    values = fetch_keys(
        "https://example.azconfig.io", "test-id", "c2VjcmV0", client=client
    )

    assert values == {"FIRST": "1", "SECOND": "2"}


def test_only_the_variables_of_the_agent_are_taken_from_the_store(monkeypatch):
    def fake_get(url, headers=None, timeout=None):
        return _response(
            200,
            {
                "items": [
                    {"key": "BITBUCKET_APP_PASSWORD", "value": "from-the-store"},
                    {"key": "SOMETHING_ELSE", "value": "ignored"},
                ]
            },
        )

    monkeypatch.setattr("deploy_agent.appconfig.httpx.get", fake_get)
    env = {"AZURE_APP_CONFIG_CONNECTION_STRING": CONNECTION_STRING}

    applied = load_app_configuration(env)

    assert applied == ["BITBUCKET_APP_PASSWORD"]
    assert env["BITBUCKET_APP_PASSWORD"] == "from-the-store"
    assert "SOMETHING_ELSE" not in env


def test_a_value_that_is_already_in_the_environment_wins(monkeypatch):
    def fake_get(url, headers=None, timeout=None):
        return _response(
            200, {"items": [{"key": "BITBUCKET_APP_PASSWORD", "value": "from-the-store"}]}
        )

    monkeypatch.setattr("deploy_agent.appconfig.httpx.get", fake_get)
    env = {
        "AZURE_APP_CONFIG_CONNECTION_STRING": CONNECTION_STRING,
        "BITBUCKET_APP_PASSWORD": "from-the-shell",
    }

    applied = load_app_configuration(env)

    assert applied == []
    assert env["BITBUCKET_APP_PASSWORD"] == "from-the-shell"


def test_without_a_connection_string_nothing_is_read(monkeypatch):
    def fake_get(url, headers=None, timeout=None):  # pragma: no cover
        raise AssertionError("the store must not be called")

    monkeypatch.setattr("deploy_agent.appconfig.httpx.get", fake_get)

    assert load_app_configuration({}) == []


def test_a_store_that_cannot_be_reached_is_not_an_error(monkeypatch):
    def fake_get(url, headers=None, timeout=None):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr("deploy_agent.appconfig.httpx.get", fake_get)
    env = {"AZURE_APP_CONFIG_CONNECTION_STRING": CONNECTION_STRING}

    assert load_app_configuration(env) == []
    assert env == {"AZURE_APP_CONFIG_CONNECTION_STRING": CONNECTION_STRING}


def test_the_status_reports_the_reason_when_the_store_is_refused(monkeypatch):
    def fake_get(url, headers=None, timeout=None):
        return _response(401, {"error": "denied"})

    monkeypatch.setattr("deploy_agent.appconfig.httpx.get", fake_get)

    keys, error = app_configuration_status(CONNECTION_STRING)

    assert keys == []
    assert error == "HTTP 401"


def test_the_status_lists_the_variables_the_agent_understands(monkeypatch):
    def fake_get(url, headers=None, timeout=None):
        return _response(
            200,
            {
                "items": [
                    {"key": "BITBUCKET_APP_PASSWORD", "value": "secret"},
                    {"key": "SOMETHING_ELSE", "value": "ignored"},
                ]
            },
        )

    monkeypatch.setattr("deploy_agent.appconfig.httpx.get", fake_get)

    keys, error = app_configuration_status(CONNECTION_STRING)

    assert error == ""
    assert keys == ["BITBUCKET_APP_PASSWORD"]