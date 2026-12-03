"""Tests for the artifact generators."""

from __future__ import annotations

import yaml

from deploy_agent.generators import render_dockerfile, render_manifests, render_pipeline
from deploy_agent.models import DeploymentRequest, RepositoryRef, ServiceConnectionRefs, StackSpec


def _request() -> DeploymentRequest:
    return DeploymentRequest(
        repository=RepositoryRef(provider="bitbucket", url="https://bitbucket.org/oumacavin/app", branch="main"),
        service_name="hello-world",
        namespace="apps",
        image_repository="helloworld",
        live_url_host="app.example.com",
        workspace_repository=RepositoryRef(provider="local", url="oumacavin/deployment-workspace", branch="main"),
        service_connections=ServiceConnectionRefs(
            source="bitbucket-cloud", registry="acr", cluster="aks"
        ),
    )


def test_dockerfile_uses_multistage_build():
    dockerfile = render_dockerfile(StackSpec(language="node", framework="express", port=3000))
    assert "FROM node:20-alpine AS build" in dockerfile
    assert "EXPOSE 3000" in dockerfile
    assert "ENV PORT=3000" in dockerfile


def test_pipeline_declares_bitbucket_repository_and_manifest_task():
    pipeline = render_pipeline(
        _request(),
        StackSpec(language="node", framework="express", port=3000),
        image_repository="helloworld",
        image_tag="20260101-abcdef",
        source_endpoint="bitbucket-cloud",
        registry_endpoint="acr",
        cluster_endpoint="aks",
    )
    parsed = yaml.safe_load(pipeline)

    repository = parsed["resources"]["repositories"][0]
    assert repository["type"] == "bitbucket"
    assert repository["endpoint"] == "bitbucket-cloud"
    assert repository["name"] == "oumacavin/app"

    tasks = [
        step.get("task")
        for stage in parsed["stages"]
        for job in stage["jobs"]
        for step in job["steps"]
    ]
    assert "Docker@2" in tasks
    assert "KubernetesManifest@1" in tasks
    assert "__" not in pipeline


def test_manifests_render_expected_objects():
    manifests = render_manifests(
        _request(),
        StackSpec(language="node", framework="express", port=3000),
        "helloworld",
        "20260101-abcdef",
    )
    assert set(manifests) == {"k8s/deployment.yaml", "k8s/service.yaml", "k8s/ingress.yaml"}

    deployment = yaml.safe_load(manifests["k8s/deployment.yaml"])
    assert deployment["kind"] == "Deployment"
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert container["image"] == "helloworld:20260101-abcdef"
    assert container["ports"][0]["containerPort"] == 3000
    assert container["resources"]["limits"]["memory"] == "512Mi"

    ingress = yaml.safe_load(manifests["k8s/ingress.yaml"])
    assert ingress["spec"]["rules"][0]["host"] == "app.example.com"
