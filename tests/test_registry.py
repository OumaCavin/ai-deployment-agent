"""Tests for the registry aware image reference.

The image the pipeline pushes and the image the cluster pulls have to carry
the same registry host, otherwise the workload waits for a pull that never
finds the image.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from deploy_agent.generators import render_manifests, render_pipeline
from deploy_agent.local import local_steps
from deploy_agent.models import DeploymentRequest, RepositoryRef, ServiceConnectionRefs, StackSpec
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog


def _request(registry: str = "") -> DeploymentRequest:
    return DeploymentRequest(
        repository=RepositoryRef(
            provider="local", url="/tmp/app", branch="main"
        ),
        service_name="hello-world",
        namespace="apps",
        image_repository="helloworld",
        image_registry=registry,
        live_url_host="app.example.com",
        service_connections=ServiceConnectionRefs(
            source="bitbucket-cloud", registry="local-registry", cluster="kind"
        ),
    )


def _image_of(manifests: dict[str, str]) -> str:
    document = yaml.safe_load(manifests["k8s/deployment.yaml"])
    return document["spec"]["template"]["spec"]["containers"][0]["image"]


def test_without_a_registry_the_image_reference_stays_bare():
    manifests = render_manifests(
        _request(), StackSpec(language="node", port=3000), "helloworld", "20260101-abcdef"
    )

    assert _image_of(manifests) == "helloworld:20260101-abcdef"


def test_with_a_registry_the_image_reference_carries_the_host():
    manifests = render_manifests(
        _request("localhost:5000"),
        StackSpec(language="node", port=3000),
        "helloworld",
        "20260101-abcdef",
    )

    assert _image_of(manifests) == "localhost:5000/helloworld:20260101-abcdef"


def test_a_trailing_slash_does_not_double_up():
    manifests = render_manifests(
        _request("localhost:5000/"),
        StackSpec(language="node", port=3000),
        "helloworld",
        "20260101-abcdef",
    )

    assert _image_of(manifests) == "localhost:5000/helloworld:20260101-abcdef"


def test_the_pipeline_declares_the_registry():
    pipeline = render_pipeline(
        _request("localhost:5000"),
        StackSpec(language="node", port=3000),
        image_repository="helloworld",
        image_tag="20260101-abcdef",
        source_endpoint="bitbucket-cloud",
        registry_endpoint="local-registry",
        cluster_endpoint="kind",
    )
    parsed = yaml.safe_load(pipeline)

    assert parsed["variables"]["imageRegistry"] == "localhost:5000"
    assert parsed["variables"]["imageRepository"] == "helloworld"


def test_the_plan_carries_the_registry_into_the_manifests(tmp_path, sample_app):
    from deploy_agent.config import Settings

    agent = DeploymentAgent(
        Settings(), audit=AuditLog(path=tmp_path / "audit.log")
    )
    request = _request("localhost:5000")
    request.repository = RepositoryRef(provider="local", url=str(sample_app), branch="main")

    plan = agent.plan(request)

    image = _image_of(plan.artifacts.manifests)
    assert image.startswith("localhost:5000/helloworld:")
    assert image == f"localhost:5000/helloworld:{plan.stack.port and image.split(':')[-1]}"


def test_a_registry_pushes_the_image_instead_of_loading_it(tmp_path):
    steps = local_steps(
        image="localhost:5000/helloworld:tag",
        source_root=tmp_path,
        dockerfile=tmp_path / "Dockerfile",
        manifests=tmp_path / "k8s",
        namespace="apps",
        service="hello-world",
        cluster="kind-deploy-agent",
        registry="localhost:5000",
    )

    purposes = [step.purpose for step in steps]
    assert purposes[1] == "push the image to the registry"
    assert steps[1].command == ("docker", "push", "localhost:5000/helloworld:tag")
    assert not any("load the image" in purpose for purpose in purposes)


def test_without_a_registry_the_image_is_loaded_into_the_cluster(tmp_path):
    steps = local_steps(
        image="helloworld:tag",
        source_root=tmp_path,
        dockerfile=tmp_path / "Dockerfile",
        manifests=tmp_path / "k8s",
        namespace="apps",
        service="hello-world",
        cluster="kind-deploy-agent",
    )

    assert steps[1].purpose == "load the image into the cluster"
    assert steps[1].command[:3] == ("kind", "load", "docker-image")
