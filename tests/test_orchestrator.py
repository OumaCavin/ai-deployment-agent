"""Tests for the deployment orchestrator."""

from __future__ import annotations

from pathlib import Path

import pytest

from deploy_agent.models import DeploymentRequest, RepositoryRef, ServiceConnectionRefs
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog

from conftest import FakeAzureDevOps, FakeKubernetes


def _request(sample_app: Path) -> DeploymentRequest:
    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(sample_app), branch="main"),
        service_name="hello-world",
        namespace="apps",
        image_repository="helloworld",
        live_url_host="app.example.com",
        workspace_repository=RepositoryRef(provider="local", url="oumacavin/deployment-workspace", branch="main"),
        service_connections=ServiceConnectionRefs(
            source="bitbucket-cloud", registry="acr", cluster="aks"
        ),
    )


def test_adapters_are_built_from_settings_when_not_supplied(tmp_path, sample_app):
    from deploy_agent.config import AzureDevOpsSettings, BitbucketSettings, Settings

    configured = Settings(
        azure_devops=AzureDevOpsSettings(
            organization="example-org", project="example-project", pat="secret-token"
        ),
        bitbucket=BitbucketSettings(
            workspace="oumacavin", repository="hello-world", app_password="token"
        ),
    )
    agent = DeploymentAgent(configured, audit=AuditLog(path=tmp_path / "audit.log"))

    assert agent.bitbucket_configured is True
    assert agent.azure_devops_configured is True


def test_plan_generates_artifacts_without_cloud_calls(settings, sample_app, tmp_path):
    agent = DeploymentAgent(
        settings,
        ado=FakeAzureDevOps(),
        kube=FakeKubernetes(),
        audit=AuditLog(path=tmp_path / "audit.log"),
    )
    plan = agent.plan(_request(sample_app))

    assert plan.stack.language == "node"
    assert plan.stack.port == 3000
    assert "Dockerfile" in plan.artifacts.as_file_map()
    assert "azure-pipelines.yaml" in plan.artifacts.as_file_map()
    assert plan.requires_approval is True


def test_plan_reports_missing_configuration(settings, sample_app, tmp_path):
    request = _request(sample_app)
    request.live_url_host = ""
    request.service_connections = ServiceConnectionRefs()
    agent = DeploymentAgent(settings, audit=AuditLog(path=tmp_path / "audit.log"))
    plan = agent.plan(request)

    assert any("live URL" in finding for finding in plan.findings)
    assert any("service connection" in finding for finding in plan.findings)


def test_the_local_path_publishes_an_address_without_a_host(
    settings, sample_app, tmp_path
):
    """The local path reaches the application through its own tunnel.

    The tunnel is opened by the agent, so a plan of the local path needs
    no host and reports no missing one.
    """
    request = _request(sample_app)
    request.target = "local"
    request.live_url_host = ""
    agent = DeploymentAgent(settings, audit=AuditLog(path=tmp_path / "audit.log"))

    plan = agent.plan(request)

    assert not any("live URL" in finding for finding in plan.findings)


def test_publish_writes_artifact_tree(settings, sample_app, tmp_path):
    agent = DeploymentAgent(settings, audit=AuditLog(path=tmp_path / "audit.log"))
    plan = agent.plan(_request(sample_app))
    destination = tmp_path / "workspace"
    agent.publish(plan, destination)

    assert (destination / "Dockerfile").is_file()
    assert (destination / "azure-pipelines.yaml").is_file()
    assert (destination / "k8s" / "deployment.yaml").is_file()


def test_execute_requires_an_approver(settings, sample_app, tmp_path):
    agent = DeploymentAgent(settings, ado=FakeAzureDevOps(), audit=AuditLog(path=tmp_path / "audit.log"))
    plan = agent.plan(_request(sample_app))

    with pytest.raises(PermissionError):
        agent.execute(plan, "")


def test_execute_creates_pipeline_and_runs_it(settings, sample_app, tmp_path):
    ado = FakeAzureDevOps()
    agent = DeploymentAgent(settings, ado=ado, audit=AuditLog(path=tmp_path / "audit.log"))
    plan = agent.plan(_request(sample_app))

    job = agent.execute(plan, "cavin.otieno")

    assert ado.pipelines[0]["yaml_path"] == "hello-world/azure-pipelines.yaml"
    assert ado.pipelines[0]["repository"]["name"] == "oumacavin/deployment-workspace"
    assert ado.runs[0]["source_repository"]["type"] == "bitbucket"
    assert job.status == "pipeline_created"
    assert job.approved_by == "cavin.otieno"


def test_workspace_repository_type_is_carried_to_the_pipeline(settings, sample_app, tmp_path):
    ado = FakeAzureDevOps()
    agent = DeploymentAgent(settings, ado=ado, audit=AuditLog(path=tmp_path / "audit.log"))
    request = _request(sample_app)
    request.workspace_repository_type = "bitbucket"
    plan = agent.plan(request)

    agent.execute(plan, "cavin.otieno")

    repository = ado.pipelines[0]["repository"]
    assert repository["name"] == "oumacavin/deployment-workspace"
    assert repository["type"] == "bitbucket"


def test_observe_reports_findings_and_live_url(settings, sample_app, tmp_path):
    ado = FakeAzureDevOps()
    kube = FakeKubernetes(
        states=[{"name": "api-1", "phase": "Running", "restarts": 5, "last_exit_code": 137, "last_reason": "OOMKilled"}],
        event_messages=["Back-off restarting failed container"],
        log_lines=["ERROR java.lang.OutOfMemoryError"],
    )
    agent = DeploymentAgent(settings, ado=ado, kube=kube, audit=AuditLog(path=tmp_path / "audit.log"))
    plan = agent.plan(_request(sample_app))
    job = agent.execute(plan, "cavin.otieno")

    agent.observe(job)

    assert job.findings
    assert job.findings[0].signature == "out_of_memory"
    assert job.live_url == "https://app.example.com"


def test_remediation_requires_approval_and_runs_allowlisted_action(settings, sample_app, tmp_path):
    ado = FakeAzureDevOps()
    kube = FakeKubernetes(
        states=[{"name": "api-1", "phase": "Running", "restarts": 5, "last_exit_code": 137, "last_reason": "OOMKilled"}],
    )
    agent = DeploymentAgent(settings, ado=ado, kube=kube, audit=AuditLog(path=tmp_path / "audit.log"))
    plan = agent.plan(_request(sample_app))
    job = agent.execute(plan, "cavin.otieno")
    agent.observe(job)
    actions = agent.propose_remediation(job)

    with pytest.raises(PermissionError):
        agent.remediate(job, actions[0].id, "")

    agent.remediate(job, actions[0].id, "cavin.otieno")
    assert kube.executed
    assert job.status == "remediated"

def test_publish_removes_a_file_of_an_earlier_plan(settings, sample_app, tmp_path):
    """A leftover would be applied to the cluster next to the new artifacts."""
    agent = DeploymentAgent(settings, audit=AuditLog(path=tmp_path / "audit.log"))
    plan = agent.plan(_request(sample_app))
    destination = tmp_path / "workspace"
    agent.publish(plan, destination)
    stale = destination / "k8s" / "leftover.yaml"
    stale.write_text("kind: Ingress" + chr(10), encoding="utf-8")

    agent.publish(plan, destination)

    assert not stale.exists()
    assert (destination / "k8s" / "deployment.yaml").is_file()
    assert (destination / "k8s" / "ingress.yaml").is_file()

