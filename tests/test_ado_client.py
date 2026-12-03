"""Tests for the Azure DevOps project and service connection endpoints."""

from __future__ import annotations

import json

import httpx
import pytest

from deploy_agent.config import AzureDevOpsSettings
from deploy_agent.errors import ConfigurationError
from deploy_agent.integrations.azure_devops import AzureDevOpsClient, AzureDevOpsError


def _client(handler, project: str = "example-project") -> AzureDevOpsClient:
    settings = AzureDevOpsSettings(
        organization="example-org", project=project, pat="secret-token"
    )
    transport = httpx.MockTransport(handler)
    return AzureDevOpsClient(settings, client=httpx.Client(transport=transport))


def test_create_project_posts_the_project_to_the_organization():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "p2", "name": "DeploymentPlatform"})

    client = _client(handler)
    created = client.create_project(
        name="DeploymentPlatform", description="deployment target", visibility="private"
    )

    assert created["name"] == "DeploymentPlatform"
    assert captured["url"].endswith("/example-org/_apis/projects?api-version=7.1")
    assert captured["body"]["name"] == "DeploymentPlatform"
    assert captured["body"]["visibility"] == "private"
    assert captured["body"]["capabilities"]["versionControl"]["sourceControlType"] == "Git"


def test_list_projects_returns_the_projects():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"value": [{"name": "one", "id": "p1"}]})

    client = _client(handler)

    assert client.list_projects() == [{"name": "one", "id": "p1"}]


def test_list_service_connections_reads_the_project():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(200, json={"value": [{"name": "acr", "id": 1}]})

    client = _client(handler)

    assert client.list_service_connections() == [{"name": "acr", "id": 1}]
    assert "/example-org/example-project/_apis/serviceendpoint/endpoints" in captured["url"]


def test_a_response_that_is_not_json_is_reported_clearly():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>sign in</html>")

    client = _client(handler)

    with pytest.raises(AzureDevOpsError) as error:
        client.list_projects()

    assert "not JSON" in str(error.value)


def test_a_connection_failure_is_reported_clearly():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host")

    client = _client(handler)

    with pytest.raises(AzureDevOpsError) as error:
        client.list_projects()

    assert "ConnectError" in str(error.value)


def test_a_project_is_required_before_a_project_scoped_call():
    client = _client(lambda request: httpx.Response(200, json={}), project="")

    with pytest.raises(ConfigurationError) as error:
        client.list_service_connections()

    assert "no Azure DevOps project is configured" in str(error.value)
