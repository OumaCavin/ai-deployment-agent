"""Tests for the Bitbucket Cloud adapter."""

from __future__ import annotations

import json

import httpx

from deploy_agent.config import BitbucketSettings
from deploy_agent.integrations.bitbucket import (
    BitbucketClient,
    parse_repository_reference,
)


def _client(handler) -> BitbucketClient:
    settings = BitbucketSettings(
        workspace="oumacavin",
        repository="hello-world",
        username="cavin",
        app_password="secret-app-password",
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


def test_create_repository_honours_an_explicit_workspace():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(201, json={"slug": "hello-world"})

    client = _client(handler)
    client.create_repository(repository_slug="hello-world", workspace="anotherworkspace")

    assert captured["url"].endswith("/repositories/anotherworkspace/hello-world")
