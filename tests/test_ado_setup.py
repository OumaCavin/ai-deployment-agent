"""Tests for the Azure DevOps project and connection commands."""

from __future__ import annotations

import json

import pytest

from deploy_agent.cli import main
from deploy_agent.errors import ConfigurationError


class FakeAzureDevOpsClient:
    """Records the calls the setup commands make."""

    instances: list["FakeAzureDevOpsClient"] = []

    def __init__(self, settings, client=None) -> None:
        self.settings = settings
        self.created_endpoints: list[dict] = []
        self.created_projects: list[dict] = []
        FakeAzureDevOpsClient.instances.append(self)

    def list_projects(self):
        return [{"name": "DeploymentPlatform", "id": "p1", "state": "wellFormed"}]

    def create_project(self, *, name, description="", visibility="private"):
        self.created_projects.append(
            {"name": name, "description": description, "visibility": visibility}
        )
        return {"id": "p2", "name": name, "visibility": visibility}

    def list_service_connections(self):
        return [{"id": 1, "name": "acr-service-connection", "type": "dockerregistry", "isReady": True}]

    def list_service_endpoint_types(self, type_name=None):
        return [
            {
                "name": "dockerregistry",
                "displayName": "Docker Registry",
                "authenticationSchemes": [
                    {
                        "scheme": "UsernamePassword",
                        "inputDescriptors": [
                            {"id": "username", "validation": {"isRequired": True}},
                            {"id": "password", "validation": {"isRequired": True}},
                        ],
                    }
                ],
            }
        ]

    def create_service_endpoint(self, endpoint):
        self.created_endpoints.append(endpoint)
        return {
            "id": 7,
            "name": endpoint.get("name", ""),
            "type": endpoint.get("type", ""),
            "isReady": True,
        }


@pytest.fixture(autouse=True)
def fake_client(monkeypatch, tmp_path):
    FakeAzureDevOpsClient.instances = []
    monkeypatch.setattr(
        "deploy_agent.integrations.AzureDevOpsClient", FakeAzureDevOpsClient
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("AZURE_DEVOPS_ORG", "example-org")
    monkeypatch.setenv("AZURE_DEVOPS_PAT", "secret-token")
    for name in ("AZURE_CONTAINER_REGISTRY_USERNAME", "AZURE_CONTAINER_REGISTRY_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    return FakeAzureDevOpsClient


def test_project_create_sends_the_project(capsys):
    exit_code = main(["project-create", "--name", "DeploymentPlatform", "--visibility", "private"])

    created = FakeAzureDevOpsClient.instances[0].created_projects
    assert exit_code == 0
    assert created == [{"name": "DeploymentPlatform", "description": "", "visibility": "private"}]
    assert "DeploymentPlatform" in capsys.readouterr().out


def test_service_connection_create_sends_the_endpoint(monkeypatch):
    monkeypatch.setenv("AZURE_CONTAINER_REGISTRY_USERNAME", "acrhelloworld")
    monkeypatch.setenv("AZURE_CONTAINER_REGISTRY_PASSWORD", "s3cret-value")

    exit_code = main(
        [
            "service-connection-create",
            "--type",
            "dockerregistry",
            "--name",
            "acr-service-connection",
        ]
    )

    assert exit_code == 0
    endpoint = FakeAzureDevOpsClient.instances[0].created_endpoints[0]
    assert endpoint["name"] == "acr-service-connection"
    assert endpoint["type"] == "dockerregistry"


def test_service_connection_create_reports_a_missing_credential(capsys, monkeypatch):
    monkeypatch.setenv("AZURE_CONTAINER_REGISTRY_USERNAME", "acrhelloworld")

    exit_code = main(
        [
            "service-connection-create",
            "--type",
            "dockerregistry",
            "--name",
            "acr-service-connection",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "container registry credentials are missing" in captured.err
    assert FakeAzureDevOpsClient.instances[0].created_endpoints == []


def test_service_connection_create_dry_run_hides_the_secret(monkeypatch, capsys):
    monkeypatch.setenv("AZURE_CONTAINER_REGISTRY_USERNAME", "acrhelloworld")
    monkeypatch.setenv("AZURE_CONTAINER_REGISTRY_PASSWORD", "s3cret-value")

    exit_code = main(
        [
            "service-connection-create",
            "--type",
            "dockerregistry",
            "--name",
            "acr-service-connection",
            "--dry-run",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "s3cret-value" not in output
    assert "***redacted***" in output
    assert FakeAzureDevOpsClient.instances[0].created_endpoints == []


def test_service_connection_create_validates_against_the_live_descriptor(monkeypatch, capsys):
    monkeypatch.setenv("AZURE_CONTAINER_REGISTRY_USERNAME", "acrhelloworld")
    monkeypatch.setenv("AZURE_CONTAINER_REGISTRY_PASSWORD", "s3cret-value")

    class StrictClient(FakeAzureDevOpsClient):
        def list_service_endpoint_types(self, type_name=None):
            return [
                {
                    "name": "dockerregistry",
                    "authenticationSchemes": [
                        {
                            "scheme": "UsernamePassword",
                            "inputDescriptors": [
                                {"id": "username", "validation": {"isRequired": True}},
                                {"id": "password", "validation": {"isRequired": True}},
                                {"id": "tenantid", "validation": {"isRequired": True}},
                            ],
                        }
                    ],
                }
            ]

    monkeypatch.setattr("deploy_agent.integrations.AzureDevOpsClient", StrictClient)

    exit_code = main(
        [
            "service-connection-create",
            "--type",
            "dockerregistry",
            "--name",
            "acr-service-connection",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "tenantid" in captured.err


def test_service_connection_list_prints_the_connections(capsys):
    exit_code = main(["service-connection-list"])

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "acr-service-connection" in output
    assert "dockerregistry" in output


def test_service_connection_types_prints_the_requirements(capsys):
    exit_code = main(["service-connection-types", "--type", "dockerregistry"])

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "dockerregistry" in output
    assert "username, password" in output


def test_a_command_without_credentials_reports_the_remedy(monkeypatch, capsys):
    monkeypatch.delenv("AZURE_DEVOPS_ORG", raising=False)
    monkeypatch.delenv("AZURE_DEVOPS_PAT", raising=False)

    exit_code = main(["project-list"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "Azure DevOps credentials are not configured" in captured.err
    assert "AZURE_DEVOPS_ORG" in captured.err
