"""Tests for the HTTP portal."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from deploy_agent.config import Settings

from conftest import FakeAzureDevOps, FakeKubernetes


def test_a_plan_without_a_service_name_names_the_workload_after_the_repository(
    tmp_path, sample_app
):
    """The form may leave the name empty, and the repository supplies it."""
    app = create_app()
    client = TestClient(app)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(sample_app), "branch": "main"},
            "service_name": "",
            "namespace": "apps",
        },
    )

    assert response.status_code == 200
    assert response.json()["request"]["service_name"] == "hello-world"


def test_the_template_of_the_values_names_them_and_holds_none(tmp_path):
    """The file the operator fills in is handed out without a value."""
    application = tmp_path / "tour"
    application.mkdir()
    (application / "package.json").write_text(
        json.dumps(
            {
                "name": "tour",
                "version": "1.0.0",
                "scripts": {"start": "node server.js"},
                "dependencies": {"express": "^4.18.0"},
            }
        ),
        encoding="utf-8",
    )
    (application / "server.js").write_text(
        "const express = require('express');\n"
        "const supabase = process.env.SUPABASE_URL;\n"
        "const stripe = process.env.STRIPE_SECRET_KEY;\n"
        "app.listen(process.env.PORT || 3000);\n",
        encoding="utf-8",
    )
    app = create_app()
    client = TestClient(app)

    plan = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(application), "branch": "main"},
            "service_name": "tour",
            "namespace": "apps",
        },
    ).json()

    response = client.get(f"/api/plans/{plan['id']}/secret/template")

    assert response.status_code == 200
    body = response.json()
    assert body["filename"] == "tour-values.env"
    assert "SUPABASE_URL" in body["keys"]
    assert "SUPABASE_URL=" in body["content"]
    # The template holds no value, so it can be handed to anyone.
    assert "https://" not in body["content"]


def test_a_plan_refuses_a_service_name_the_cluster_would_not_accept(
    tmp_path, sample_app
):
    """A name the cluster rejects is refused while the plan is written."""
    app = create_app()
    client = TestClient(app)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(sample_app), "branch": "main"},
            "service_name": "Tour Service",
            "namespace": "apps",
        },
    )

    assert response.status_code == 400
    assert "not a name Kubernetes accepts" in response.json()["detail"]


def test_a_plan_refuses_a_namespace_the_cluster_would_not_accept(
    tmp_path, sample_app
):
    """An underscore in the namespace is refused by the API server."""
    app = create_app()
    client = TestClient(app)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(sample_app), "branch": "main"},
            "service_name": "hello-world",
            "namespace": "default_t2",
        },
    )

    assert response.status_code == 400
    assert "not a name Kubernetes accepts" in response.json()["detail"]


def test_health_reports_configuration(tmp_path, sample_app):
    app = create_app()
    client = TestClient(app)

    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_the_api_is_open_when_no_token_is_set(tmp_path, sample_app):
    app = create_app()
    client = TestClient(app)

    response = client.get("/api/health")

    assert response.status_code == 200


def test_the_api_asks_for_the_token_when_one_is_set(tmp_path, sample_app):
    app = create_app(settings=Settings(portal_token="s3cret-value"))
    client = TestClient(app)

    assert client.get("/api/health").status_code == 200

    refused = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(sample_app), "branch": "main"},
            "service_name": "hello-world",
            "namespace": "apps",
        },
    )
    assert refused.status_code == 401

    accepted = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(sample_app), "branch": "main"},
            "service_name": "hello-world",
            "namespace": "apps",
        },
        headers={"Authorization": "Bearer s3cret-value"},
    )
    assert accepted.status_code == 200


def test_the_prompts_of_the_agent_are_readable(tmp_path, sample_app):
    app = create_app()
    client = TestClient(app)

    response = client.get("/api/prompts")

    assert response.status_code == 200
    prompts = response.json()["prompts"]
    assert "troubleshooting" in prompts
    assert "Kubernetes troubleshooting assistant" in prompts["troubleshooting"]["system"]
    assert prompts["troubleshooting"]["used_by"]


def test_plan_endpoint_returns_generated_artifacts(tmp_path, sample_app):
    ado = FakeAzureDevOps()
    app = create_app()
    app.state.agent._ado = ado
    client = TestClient(app)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(sample_app), "branch": "main"},
            "service_name": "hello-world",
            "namespace": "apps",
            "workspace_repository": {"provider": "local", "url": "oumacavin/deployment-workspace", "branch": "main"},
            "service_connections": {"source": "bitbucket", "registry": "acr", "cluster": "aks"},
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["stack"]["language"] == "node"
    assert payload["artifacts"]["dockerfile"].startswith("# Generated by")

def test_the_portal_reports_a_missing_azure_devops_configuration(tmp_path, sample_app):
    """A missing credential is a setup, not a crash."""
    app = create_app()
    client = TestClient(app)

    client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(sample_app), "branch": "main"},
            "service_name": "hello-world",
            "namespace": "apps",
            "target": "cloud",
            "live_url_host": "app.example.com",
            "service_connections": {"source": "bitbucket", "registry": "acr", "cluster": "aks"},
        },
    )

    response = client.post("/api/jobs", json={"approver": "cavin.otieno"})

    assert response.status_code == 400
    body = response.json()
    detail = body["detail"]
    assert "Azure DevOps" in detail
    # The hint travels in the package of the failure, so the portal can
    # show what to do about it.
    assert "AZURE_DEVOPS_ORG" in body["error"]["hint"]

