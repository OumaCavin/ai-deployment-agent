"""Tests for the layout of the shared workspace repository.

Several teams share one workspace repository, so the artifacts of an
application live in a folder of their own and the pipeline definition is
published under the same path.
"""

from __future__ import annotations

from pathlib import Path

from deploy_agent.models import DeploymentRequest, RepositoryRef, StackSpec
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.config import Settings


def _request(service: str = "hello-world", workspace_path: str = "") -> DeploymentRequest:
    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url="/tmp/app"),
        service_name=service,
        workspace_path=workspace_path,
        workspace_repository=RepositoryRef(
            provider="local", url="oumacavin/deployment-workspace", branch="main"
        ),
    )


def test_the_folder_of_an_application_is_the_name_of_the_service():
    request = _request()

    assert request.workspace_folder == "hello-world"


def test_two_applications_get_two_folders():
    assert _request("checkout").workspace_folder == "checkout"
    assert _request("billing").workspace_folder == "billing"


def test_a_stated_folder_wins_over_the_name_of_the_service():
    request = _request("checkout", "team-a/checkout")

    assert request.workspace_folder == "team-a/checkout"


def test_a_folder_that_could_leave_the_repository_is_reduced():
    request = _request("checkout", "../../etc/passwd")

    assert request.workspace_folder == "etc/passwd"


def test_the_artifacts_of_an_application_land_in_its_own_folder(tmp_path):
    from deploy_agent.models import GeneratedArtifacts, DeploymentPlan

    plan = DeploymentPlan(
        id="plan1",
        request=_request("checkout"),
        stack=StackSpec(language="node"),
        artifacts=GeneratedArtifacts(
            dockerfile="FROM node:20-alpine",
            pipeline_yaml="trigger: []",
            manifests={"k8s/deployment.yaml": "kind: Deployment"},
        ),
    )
    agent = DeploymentAgent(Settings())

    agent.publish(plan, tmp_path, plan.request.workspace_folder)

    folder = tmp_path / "checkout"
    assert (folder / "Dockerfile").exists()
    assert (folder / "azure-pipelines.yaml").exists()
    assert (folder / "k8s" / "deployment.yaml").exists()
    assert not (tmp_path / "azure-pipelines.yaml").exists()


def test_the_pipeline_points_at_the_definition_of_its_own_folder(tmp_path, monkeypatch):
    from deploy_agent.models import GeneratedArtifacts, DeploymentPlan

    captured = {}

    class FakeAzureDevOps:
        def create_pipeline(self, **kwargs):
            captured.update(kwargs)
            return {"id": 42, "name": "pipeline"}

        def run_pipeline(self, **kwargs):
            captured["run"] = kwargs
            return {"id": 99, "state": "inProgress"}

        def get_build(self, build_id):
            return {"status": "completed", "result": "succeeded"}

    plan = DeploymentPlan(
        id="plan1",
        request=_request("checkout"),
        stack=StackSpec(language="node"),
        artifacts=GeneratedArtifacts(pipeline_yaml="trigger: []"),
    )
    agent = DeploymentAgent(Settings())
    agent._ado = FakeAzureDevOps()

    agent.execute(plan, "reviewer")

    assert captured["yaml_path"] == "checkout/azure-pipelines.yaml"
    assert captured["name"] == "deploy-checkout"
