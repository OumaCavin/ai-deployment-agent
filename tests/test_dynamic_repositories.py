"""Tests for the dynamic repository input.

Every team brings the address of its own repository, so the provider is read
from the address, the access is checked before anything is generated, and
the credential never reaches a plan, a job record or the audit log.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from deploy_agent.cli import _resolve_provider, main
from deploy_agent.config import BitbucketSettings, Settings
from deploy_agent.generators import render_pipeline
from deploy_agent.integrations.bitbucket import BitbucketClient
from deploy_agent.integrations.github import GitHubClient
from deploy_agent.models import DeploymentRequest, RepositoryRef, StackSpec
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.repositories import (
    RepositoryAccessError,
    parse_repository_url,
    service_name_from_url,
)


def test_the_name_of_the_workload_comes_from_the_address():
    """The repository names the workload when no name is stated."""
    assert service_name_from_url("https://github.com/OumaCavin/Tour") == "tour"
    assert (
        service_name_from_url("https://bitbucket.org/oumacavin/catalog-service")
        == "catalog-service"
    )
    assert service_name_from_url("/tmp/builds/Hello_World") == "hello-world"
    assert service_name_from_url("https://github.com/OumaCavin/tour.git") == "tour"


def test_a_bitbucket_address_is_read():
    reference = parse_repository_url("https://bitbucket.org/oumacavin/hello-world")

    assert reference.provider == "bitbucket"
    assert reference.owner == "oumacavin"
    assert reference.repository == "hello-world"
    assert reference.slug == "oumacavin/hello-world"


def test_a_github_address_is_read():
    reference = parse_repository_url("https://github.com/octocat/Hello-World")

    assert reference.provider == "github"
    assert reference.owner == "octocat"
    assert reference.repository == "Hello-World"


def test_the_decorations_of_an_address_are_ignored():
    for address in (
        "https://github.com/octocat/Hello-World.git",
        "https://github.com/octocat/Hello-World/",
        "git@github.com:octocat/Hello-World.git",
    ):
        reference = parse_repository_url(address)
        assert reference.provider == "github"
        assert reference.owner == "octocat"
        assert reference.repository == "Hello-World"


def test_a_pair_without_a_host_is_read_as_a_bitbucket_repository():
    reference = parse_repository_url("oumacavin/hello-world", default_owner="oumacavin")

    assert reference.provider == "bitbucket"
    assert reference.owner == "oumacavin"
    assert reference.repository == "hello-world"


def test_an_unsupported_host_is_refused():
    with pytest.raises(ValueError) as error:
        parse_repository_url("https://gitlab.com/team/app")

    assert "not supported" in str(error.value)


def test_the_provider_is_read_from_the_address(tmp_path):
    settings = Settings()

    assert (
        _resolve_provider("auto", "https://github.com/octocat/Hello-World", settings)
        == "github"
    )
    assert (
        _resolve_provider("auto", "https://bitbucket.org/oumacavin/hello-world", settings)
        == "bitbucket"
    )
    assert _resolve_provider("auto", str(tmp_path), settings) == "local"
    assert _resolve_provider("github", "https://bitbucket.org/w/r", settings) == "github"


def test_the_github_check_reads_the_default_branch():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["authorization"] = request.headers.get("authorization", "")
        return httpx.Response(200, json={"default_branch": "trunk"})

    client = GitHubClient(
        "secret-token", client=httpx.Client(transport=httpx.MockTransport(handler))
    )

    assert client.default_branch("octocat", "Hello-World") == "trunk"
    assert captured["authorization"] == "Bearer secret-token"


def test_a_repository_that_cannot_be_read_is_reported():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Not Found"})

    client = GitHubClient(
        "", client=httpx.Client(transport=httpx.MockTransport(handler))
    )

    with pytest.raises(RepositoryAccessError) as error:
        client.repository("octocat", "private-thing")

    assert "cannot be read" in str(error.value)


def test_the_github_clone_keeps_the_credential_out_of_the_command_line():
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["env"] = kwargs.get("env", {})
        return subprocess.CompletedProcess(command, 0, "", "")

    client = GitHubClient("secret-token", runner=fake_run)
    client.clone_repository(
        "main", Path("/tmp/github-clone"), owner="octocat", repository="Hello-World"
    )

    assert "secret-token" not in " ".join(captured["command"])
    assert "x-access-token" not in " ".join(captured["command"])
    assert captured["env"]["DEPLOY_AGENT_GIT_TOKEN"] == "secret-token"
    assert captured["env"]["GIT_ASKPASS"]
    assert captured["command"][-2].endswith("octocat/Hello-World.git")


def test_a_github_request_is_read_with_the_github_connector(monkeypatch, tmp_path):
    from deploy_agent import orchestrator

    captured = {}

    class FakeGitHub:
        def __init__(self, token: str = "") -> None:
            captured["token"] = token

        def clone_repository(self, branch, destination, owner, repository):
            captured.update(
                {"branch": branch, "owner": owner, "repository": repository}
            )
            destination.mkdir(parents=True, exist_ok=True)
            (destination / "package.json").write_text(
                json.dumps({"name": "hello-world", "scripts": {"start": "node server.js"}}),
                encoding="utf-8",
            )
            return destination

    monkeypatch.setattr(orchestrator, "GitHubClient", FakeGitHub)
    agent = DeploymentAgent(Settings())
    request = DeploymentRequest(
        repository=RepositoryRef(
            provider="github", url="https://github.com/octocat/Hello-World"
        ),
        service_name="hello-world",
    )

    plan = agent.plan(request, "secret-token")

    assert captured["token"] == "secret-token"
    assert captured["owner"] == "octocat"
    assert captured["repository"] == "Hello-World"
    assert plan.stack.language == "node"
    assert "secret-token" not in json.dumps(plan.model_dump())


def test_a_token_never_reaches_the_plan_file(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("MY_REPOSITORY_TOKEN", "secret-token")
    app = tmp_path / "app"
    app.mkdir()
    (app / "package.json").write_text(
        json.dumps({"name": "hello-world", "scripts": {"start": "node server.js"}}),
        encoding="utf-8",
    )
    plan_path = tmp_path / "plan.json"

    exit_code = main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--service",
            "hello-world",
            "--token-env",
            "MY_REPOSITORY_TOKEN",
            "--output",
            str(plan_path),
        ]
    )
    capsys.readouterr()

    assert exit_code == 0
    content = plan_path.read_text(encoding="utf-8")
    assert "secret-token" not in content
    assert "MY_REPOSITORY_TOKEN" not in content


class FakeGitHub:
    """A GitHub connector that serves one repository."""

    def __init__(self, token: str = "", branch: str = "trunk") -> None:
        self.token = token
        self.branch = branch
        self.clones: list[dict] = []

    def default_branch(self, owner: str, repository: str) -> str:
        return self.branch

    def clone_repository(self, branch, destination, owner, repository):
        self.clones.append(
            {"branch": branch, "owner": owner, "repository": repository}
        )
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "package.json").write_text(
            json.dumps({"name": "hello-world", "scripts": {"start": "node server.js"}}),
            encoding="utf-8",
        )
        return destination


def test_the_branch_is_read_from_the_repository_when_none_is_stated(monkeypatch):
    from deploy_agent import orchestrator

    fake = FakeGitHub(branch="trunk")
    monkeypatch.setattr(orchestrator, "GitHubClient", lambda token="": fake)
    agent = DeploymentAgent(Settings())
    request = DeploymentRequest(
        repository=RepositoryRef(
            provider="github",
            url="https://github.com/octocat/Hello-World",
            branch="",
        ),
        service_name="hello-world",
    )

    plan = agent.plan(request, "secret-token")

    assert plan.request.repository.branch == "trunk"
    assert fake.clones[0]["branch"] == "trunk"


def test_a_stated_branch_is_never_changed(monkeypatch):
    from deploy_agent import orchestrator

    fake = FakeGitHub(branch="trunk")
    monkeypatch.setattr(orchestrator, "GitHubClient", lambda token="": fake)
    agent = DeploymentAgent(Settings())
    request = DeploymentRequest(
        repository=RepositoryRef(
            provider="github",
            url="https://github.com/octocat/Hello-World",
            branch="release/2.0",
        ),
        service_name="hello-world",
    )

    plan = agent.plan(request, "secret-token")

    assert plan.request.repository.branch == "release/2.0"
    assert fake.clones[0]["branch"] == "release/2.0"


def test_a_transient_token_replaces_the_configured_bitbucket_credential():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["authorization"] = request.headers.get("authorization", "")
        return httpx.Response(200, json={"mainbranch": {"name": "main"}})

    client = BitbucketClient(
        BitbucketSettings(
            workspace="oumacavin",
            repository="hello-world",
            app_password="configured",
        ),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    client.with_token("transient").repository("oumacavin", "hello-world")

    assert captured["authorization"] == "Bearer transient"


def test_a_local_path_is_not_a_repository_address():
    with pytest.raises(ValueError) as error:
        parse_repository_url("/workspace/application")

    assert "local path" in str(error.value)


def test_the_pipeline_of_a_github_source_names_the_github_repository():
    request = DeploymentRequest(
        repository=RepositoryRef(
            provider="github",
            url="https://github.com/octocat/Hello-World",
            branch="main",
        ),
        service_name="hello-world",
    )

    pipeline = render_pipeline(
        request,
        StackSpec(language="node", framework="express", port=3000),
        image_repository="hello-world",
        image_tag="tag",
        source_endpoint="github-service-connection",
        registry_endpoint="acr-service-connection",
        cluster_endpoint="kubernetes-service-connection",
    )

    assert "type: gitHub" in pipeline
    assert "name: octocat/Hello-World" in pipeline


def test_the_api_reads_the_provider_from_the_address(monkeypatch):
    from deploy_agent import orchestrator
    from deploy_agent.api import create_app

    fake = FakeGitHub(branch="trunk")
    monkeypatch.setattr(orchestrator, "GitHubClient", lambda token="": fake)
    client = TestClient(create_app())

    response = client.post(
        "/api/repositories/validate",
        json={
            "url": "https://github.com/octocat/Hello-World",
            "token": "secret-token",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["accessible"] is True
    assert payload["provider"] == "github"
    assert payload["owner"] == "octocat"
    assert payload["repository"] == "Hello-World"
    assert payload["branch"] == "trunk"
    assert "secret-token" not in json.dumps(payload)


def test_the_api_builds_a_plan_from_any_address(monkeypatch):
    from deploy_agent import orchestrator
    from deploy_agent.api import create_app

    fake = FakeGitHub(branch="trunk")
    monkeypatch.setattr(orchestrator, "GitHubClient", lambda token="": fake)
    client = TestClient(create_app())

    response = client.post(
        "/api/plans",
        json={
            "repository": {
                "provider": "auto",
                "url": "https://github.com/octocat/Hello-World",
            },
            "repository_token": "secret-token",
            "service_name": "hello-world",
            "namespace": "apps",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["request"]["repository"]["provider"] == "github"
    assert payload["request"]["repository"]["branch"] == "trunk"
    assert payload["stack"]["language"] == "node"
    assert "secret-token" not in json.dumps(payload)


def test_the_audit_names_the_repository_and_no_credential(monkeypatch, tmp_path):
    from deploy_agent import orchestrator

    monkeypatch.chdir(tmp_path)
    fake = FakeGitHub()
    monkeypatch.setattr(orchestrator, "GitHubClient", lambda token="": fake)
    agent = DeploymentAgent(Settings())
    request = DeploymentRequest(
        repository=RepositoryRef(
            provider="github", url="https://github.com/octocat/Hello-World"
        ),
        service_name="hello-world",
    )

    agent.plan(request, "secret-token")

    content = (tmp_path / "audit" / "agent.log").read_text(encoding="utf-8")
    assert "octocat/Hello-World" in content
    assert "secret-token" not in content
