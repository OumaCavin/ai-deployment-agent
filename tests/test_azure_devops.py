"""Tests for the Azure DevOps REST client."""

from __future__ import annotations

import base64
import json

import httpx

from deploy_agent.config import AzureDevOpsSettings
from deploy_agent.integrations.azure_devops import AzureDevOpsClient


def _client(handler) -> AzureDevOpsClient:
    settings = AzureDevOpsSettings(
        organization="example-org", project="example-project", pat="secret-token"
    )
    transport = httpx.MockTransport(handler)
    return AzureDevOpsClient(settings, client=httpx.Client(transport=transport))


def test_create_pipeline_sends_yaml_configuration_with_repository():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"id": 42, "name": "demo"})

    client = _client(handler)
    result = client.create_pipeline(
        name="demo",
        folder="/",
        yaml_path="azure-pipelines.yaml",
        repository={"id": "repo-id", "name": "DeploymentPlatform/deployment-workspace", "type": "azureReposGit"},
    )

    assert result["id"] == 42
    assert captured["url"].endswith("/example-org/example-project/_apis/pipelines?api-version=7.1")
    configuration = captured["body"]["configuration"]
    assert configuration["type"] == "yaml"
    assert configuration["path"] == "azure-pipelines.yaml"
    assert configuration["repository"]["name"] == "DeploymentPlatform/deployment-workspace"

    expected = base64.b64encode(b":secret-token").decode()
    assert captured["auth"] == f"Basic {expected}"


def test_run_pipeline_sends_repository_resource():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": 99})

    client = _client(handler)
    client.run_pipeline(
        pipeline_id=42,
        source_repository={"name": "oumacavin/app", "type": "bitbucket"},
        variables={"environment": "dev"},
    )

    assert "/_apis/pipelines/42/runs" in captured["url"]
    repository = captured["body"]["resources"]["repositories"]["source"]["repository"]
    assert repository["type"] == "bitbucket"
    assert captured["body"]["variables"]["environment"]["value"] == "dev"


def test_get_build_reads_status_and_result():
    def handler(request: httpx.Request) -> httpx.Response:
        assert "/_apis/build/7" in str(request.url)
        return httpx.Response(200, json={"id": 7, "status": "completed", "result": "succeeded"})

    client = _client(handler)
    build = client.get_build(7)
    assert build["status"] == "completed"
    assert build["result"] == "succeeded"
