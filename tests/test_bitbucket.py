"""Tests for the Bitbucket Cloud adapter."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx

from deploy_agent.config import BitbucketSettings
from deploy_agent.integrations import bitbucket as bitbucket_module
from deploy_agent.integrations.bitbucket import (
    BitbucketClient,
    parse_repository_reference,
)


def _client(handler, auth_style: str = "bearer") -> BitbucketClient:
    settings = BitbucketSettings(
        workspace="oumacavin",
        repository="hello-world",
        username="",
        app_password="secret-app-password",
        auth_style=auth_style,
    )
    transport = httpx.MockTransport(handler)
    return BitbucketClient(settings, client=httpx.Client(transport=transport))


def test_parse_repository_reference_extracts_workspace_and_slug():
    assert parse_repository_reference("https://bitbucket.org/oumacavin/hello-world") == (
        "oumacavin",
        "hello-world",
    )
    assert parse_repository_reference("oumacavin/hello-world") == ("oumacavin", "hello-world")
    assert parse_repository_reference("https://bitbucket.org/oumacavin/hello-world/") == (
        "oumacavin",
        "hello-world",
    )
    assert parse_repository_reference("hello-world") == ("oumacavin", "hello-world")


def test_create_repository_posts_to_the_named_workspace():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["method"] = request.method
        captured["body"] = json.loads(request.content)
        return httpx.Response(201, json={"slug": "hello-world", "workspace": {"slug": "oumacavin"}})

    client = _client(handler)
    created = client.create_repository(
        repository_slug="hello-world", description="sample application"
    )

    assert created["slug"] == "hello-world"
    assert captured["method"] == "POST"
    assert captured["url"].endswith("/repositories/oumacavin/hello-world")
    assert captured["body"]["scm"] == "git"
    assert captured["body"]["is_private"] is True
    assert captured["body"]["description"] == "sample application"


def test_api_token_requests_carry_a_bearer_header():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(201, json={"slug": "hello-world"})

    client = _client(handler)
    client.create_repository(repository_slug="hello-world")

    assert captured["auth"] == "Bearer secret-app-password"


def test_app_password_requests_fall_back_to_basic_authentication():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(201, json={"slug": "hello-world"})

    client = _client(handler, auth_style="basic")
    client.create_repository(repository_slug="hello-world")

    assert captured["auth"].startswith("Basic ")


def test_git_credentials_use_the_static_api_token_user():
    settings = BitbucketSettings(
        workspace="oumacavin", repository="hello-world", app_password="secret-app-password"
    )
    client = BitbucketClient(settings)
    username, _ = client._auth()
    assert username == "x-bitbucket-api-token-auth"


def test_list_files_reads_the_branch_listing(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/src/main/")
        return httpx.Response(
            200,
            json={
                "values": [
                    {"type": "commit_file", "path": "package.json"},
                    {"type": "commit_directory", "path": "src"},
                ]
            },
        )

    client = _client(handler)
    files = client.list_files("main", workspace="oumacavin", repository_slug="hello-world")

    assert files == ["package.json"]


def test_clone_repository_uses_the_named_workspace_and_repository(monkeypatch):
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["env"] = kwargs.get("env", {})
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(bitbucket_module.subprocess, "run", fake_run)
    client = _client(lambda request: httpx.Response(200, json={}))
    client.clone_repository(
        "main", Path("/tmp/clone-target"), workspace="oumacavin", repository_slug="hello-world"
    )

    url = captured["command"][-2]
    assert "oumacavin/hello-world.git" in url
    assert captured["command"][:5] == ["git", "clone", "--quiet", "--depth", "1"]


def test_the_credential_never_reaches_the_command_line(monkeypatch):
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["env"] = kwargs.get("env", {})
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(bitbucket_module.subprocess, "run", fake_run)
    client = _client(lambda request: httpx.Response(200, json={}))
    client.clone_repository(
        "main", Path("/tmp/clone-target"), workspace="oumacavin", repository_slug="hello-world"
    )

    command = " ".join(captured["command"])
    assert "secret-app-password" not in command
    assert "x-bitbucket-api-token-auth" not in command
    assert captured["env"]["DEPLOY_AGENT_GIT_USERNAME"] == "x-bitbucket-api-token-auth"
    assert captured["env"]["DEPLOY_AGENT_GIT_TOKEN"] == "secret-app-password"
    assert captured["env"]["GIT_ASKPASS"]


def test_clone_failure_redacts_the_credential(monkeypatch):
    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 128, "", "fatal: auth failed for secret-app-password")

    monkeypatch.setattr(bitbucket_module.subprocess, "run", fake_run)
    client = _client(lambda request: httpx.Response(200, json={}))

    try:
        client.clone_repository("main", Path("/tmp/clone-target"))
    except RuntimeError as error:
        assert "secret-app-password" not in str(error)
        assert "***redacted***" in str(error)
    else:
        raise AssertionError("expected RuntimeError")


def test_create_repository_honours_an_explicit_workspace():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(201, json={"slug": "hello-world"})

    client = _client(handler)
    client.create_repository(repository_slug="hello-world", workspace="anotherworkspace")

    assert captured["url"].endswith("/repositories/anotherworkspace/hello-world")

def test_a_server_error_is_retried_and_the_repository_is_created(monkeypatch):
    monkeypatch.setattr(bitbucket_module.time, "sleep", lambda seconds: None)
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(500, json={"type": "error"})
        return httpx.Response(
            201, json={"slug": "catalog-service", "workspace": {"slug": "oumacavin"}}
        )

    client = _client(handler)
    created = client.create_repository(repository_slug="catalog-service")

    assert created["slug"] == "catalog-service"
    assert calls["count"] == 2


def test_a_repository_that_exists_is_read_instead_of_created_again(monkeypatch):
    monkeypatch.setattr(bitbucket_module.time, "sleep", lambda seconds: None)
    calls = {"post": 0, "get": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            calls["post"] += 1
            return httpx.Response(409, json={"type": "error"})
        calls["get"] += 1
        return httpx.Response(
            200, json={"slug": "catalog-service", "workspace": {"slug": "oumacavin"}}
        )

    client = _client(handler)
    created = client.create_repository(repository_slug="catalog-service")

    assert created["slug"] == "catalog-service"
    assert calls["post"] == 1
    assert calls["get"] == 1

