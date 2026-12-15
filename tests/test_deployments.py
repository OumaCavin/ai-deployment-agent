"""Tests for the history of the deployments.

The agent writes every deployment to the ledger, so the portal shows what
happened even after the process that ran it is gone. The ledger carries
the state of the workload and the inputs of the plan, and it carries no
value of the application and no credential.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from deploy_agent.deployments import ISSUE_REPEAT_THRESHOLD, DeploymentLedger
from deploy_agent.environments import (
    environment_host,
    environment_namespace,
    environment_pipeline_name,
    environment_slug,
)
from deploy_agent.models import (
    DeploymentJob,
    DeploymentRecord,
    DeploymentRequest,
    RepositoryRef,
)


def _record(
    deployment_id: str = "one",
    service: str = "hello-world",
    status: str = "deployed",
    target: str = "local",
    created_at: str = "2026-01-01T00:00:00+00:00",
    **extra,
) -> DeploymentRecord:
    payload = {
        "id": deployment_id,
        "plan_id": "plan-" + deployment_id,
        "service": service,
        "namespace": "apps",
        "target": target,
        "status": status,
        "live_url": "http://localhost:8080",
        "live_url_verified": True,
        "created_at": created_at,
        "updated_at": created_at,
        "duration_seconds": 60.0,
    }
    payload.update(extra)
    return DeploymentRecord.model_validate(payload)


def test_the_ledger_keeps_the_newest_state_of_a_deployment(tmp_path):
    """A deployment changes, and the history keeps its last state."""
    ledger = DeploymentLedger(tmp_path / "deployments.jsonl")
    ledger.record(_record(status="planned"))
    ledger.record(_record(status="deployed"))

    entries = ledger.entries()

    assert len(entries) == 1
    assert entries[0].status == "deployed"


def test_the_history_keeps_the_commit_of_the_deployment(tmp_path):
    """The row says which code went out."""
    ledger = DeploymentLedger(tmp_path / "deployments.jsonl")
    ledger.record(
        _record(
            commit_sha="a1b2c3d",
            commit_subject="feat(app): the login fix",
        )
    )

    entry = ledger.list()[0]

    assert entry.commit_sha == "a1b2c3d"
    assert entry.commit_subject == "feat(app): the login fix"


def test_the_ledger_survives_a_restart(tmp_path):
    """The history is on disk, so another process reads it."""
    path = tmp_path / "deployments.jsonl"
    DeploymentLedger(path).record(_record())

    entries = DeploymentLedger(path).entries()

    assert len(entries) == 1
    assert entries[0].service == "hello-world"


def test_the_ledger_shows_the_newest_deployment_first(tmp_path):
    """The history is read the way the portal shows it."""
    ledger = DeploymentLedger(tmp_path / "deployments.jsonl")
    ledger.record(_record(deployment_id="one", created_at="2026-01-01T00:00:00+00:00"))
    ledger.record(_record(deployment_id="two", created_at="2026-01-02T00:00:00+00:00"))

    assert [item.id for item in ledger.entries()] == ["two", "one"]


def test_the_ledger_filters_the_deployments(tmp_path):
    """The history is narrowed by the service, the path and the state."""
    ledger = DeploymentLedger(tmp_path / "deployments.jsonl")
    ledger.record(_record(deployment_id="one", service="hello-world", target="local"))
    ledger.record(_record(deployment_id="two", service="hello-world", target="cloud"))
    ledger.record(
        _record(deployment_id="three", service="shop", target="local", status="failed")
    )

    assert len(ledger.list(service="hello-world")) == 2
    assert len(ledger.list(target="local")) == 2
    assert len(ledger.list(status="failed")) == 1
    assert len(ledger.list(service="shop", target="local")) == 1
    assert len(ledger.list(limit=1)) == 1


def test_a_finding_that_repeats_is_a_problem_of_the_service(tmp_path):
    """The findings of a service are grouped, and the repeat is named."""
    ledger = DeploymentLedger(tmp_path / "deployments.jsonl")
    for index in ("one", "two"):
        ledger.record(
            _record(
                deployment_id=index,
                findings=[
                    {
                        "signature": "pod_crash",
                        "summary": "the pod crashed on start",
                        "fix_scope": "cluster",
                    }
                ],
            )
        )

    services = ledger.services()

    assert len(services) == 1
    issues = services[0]["issues"]
    assert issues[0]["signature"] == "pod_crash"
    assert issues[0]["count"] == 2
    assert issues[0]["repeated"] is True
    assert "the service" in issues[0]["recommendation"]


def test_a_finding_that_appears_once_is_not_repeated(tmp_path):
    """One finding is not yet a problem of the service."""
    ledger = DeploymentLedger(tmp_path / "deployments.jsonl")
    ledger.record(
        _record(
            findings=[
                {"signature": "pod_crash", "summary": "the pod crashed on start"}
            ]
        )
    )

    issues = ledger.services()[0]["issues"]

    assert issues[0]["count"] == 1
    assert issues[0]["repeated"] is False
    assert ISSUE_REPEAT_THRESHOLD == 2


def test_the_record_of_a_deployment_carries_no_value_of_the_application(
    tmp_path, sample_app
):
    """The ledger is written to disk, so it carries only what is shown."""
    app = create_app()
    agent = app.state.agent
    plan = agent.plan(
        DeploymentRequest(
            repository=RepositoryRef(provider="local", url=str(sample_app)),
            service_name="hello-world",
            target="local",
            namespace="apps",
        )
    )
    agent.register_plan(plan)
    job = DeploymentJob(id="job1", plan_id=plan.id, status="deployed")
    job.extra["values"] = {"DATABASE_PASSWORD": "a-value-nobody-may-read"}

    record = agent._record_for(job)
    text = json.dumps(record.model_dump())

    assert "a-value-nobody-may-read" not in text
    assert record.service == "hello-world"
    assert record.namespace == "apps"


def test_a_branch_becomes_a_name_that_a_namespace_and_a_host_accept():
    """The environment of a branch is named once, and the same way."""
    branch = "agent/20260101-abc123"

    assert environment_slug(branch) == "agent-20260101-abc123"
    assert environment_namespace("hello-world", branch) == (
        "hello-world-agent-20260101-abc123"
    )
    assert environment_host("hello-world", branch, "app.example.com") == (
        "app-agent-20260101-abc123.example.com"
    )
    assert environment_pipeline_name("hello-world", branch) == (
        "deploy-hello-world-agent-20260101-abc123"
    )


def test_the_environment_of_a_branch_has_its_own_namespace_and_address(
    tmp_path, sample_app
):
    """The branch is tested without touching the production environment."""
    app = create_app()
    agent = app.state.agent
    plan = agent.plan(
        DeploymentRequest(
            repository=RepositoryRef(
                provider="local", url=str(sample_app), branch="main"
            ),
            service_name="hello-world",
            target="local",
            namespace="apps",
            live_url_host="app.example.com",
        )
    )

    environment = agent.environment_plan(plan, "agent/20260101-abc123")

    assert environment.id != plan.id
    assert environment.request.environment == "agent-20260101-abc123"
    assert environment.request.namespace == "hello-world-agent-20260101-abc123"
    assert environment.request.live_url_host == (
        "app-agent-20260101-abc123.example.com"
    )
    assert environment.request.repository.branch == "agent/20260101-abc123"
    assert plan.request.namespace == "apps"


def test_the_portal_lists_the_deployments(tmp_path):
    """The history is on the page, and it is narrowed by the filters."""
    app = create_app()
    app.state.agent.ledger.record(_record(deployment_id="one"))
    app.state.agent.ledger.record(
        _record(deployment_id="two", service="shop", target="cloud")
    )
    client = TestClient(app)

    response = client.get("/api/deployments")

    assert response.status_code == 200
    deployments = response.json()["deployments"]
    assert len(deployments) == 2
    assert {item["service"] for item in deployments} == {"hello-world", "shop"}

    filtered = client.get("/api/deployments", params={"service": "shop"})
    assert len(filtered.json()["deployments"]) == 1


def test_the_portal_shows_one_deployment(tmp_path):
    """One deployment of the history is read on its own."""
    app = create_app()
    app.state.agent.ledger.record(_record(deployment_id="one"))
    client = TestClient(app)

    found = client.get("/api/deployments/one")
    unknown = client.get("/api/deployments/nothing")

    assert found.status_code == 200
    assert found.json()["id"] == "one"
    assert unknown.status_code == 404


def test_the_portal_lists_the_services_and_their_issues(tmp_path):
    """The findings of a service are grouped on the page."""
    app = create_app()
    for index in ("one", "two"):
        app.state.agent.ledger.record(
            _record(
                deployment_id=index,
                findings=[{"signature": "pod_crash", "summary": "the pod crashed"}],
            )
        )
    client = TestClient(app)

    response = client.get("/api/services")

    assert response.status_code == 200
    services = response.json()["services"]
    assert services[0]["service"] == "hello-world"
    assert services[0]["deployments"] == 2
    assert services[0]["issues"][0]["count"] == 2
    assert services[0]["issues"][0]["repeated"] is True


def test_the_portal_builds_the_environment_of_a_branch(tmp_path, sample_app, monkeypatch):
    """A branch of the repository is deployed as an environment of its own."""
    monkeypatch.setenv("DEPLOY_AGENT_REPOSITORY_CHANGE_TARGET", "remote")
    monkeypatch.setenv("DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED", "true")
    app = create_app()
    client = TestClient(app)
    plan = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(sample_app), "branch": "main"},
            "service_name": "hello-world",
            "namespace": "apps",
            "target": "local",
            "live_url_host": "app.example.com",
        },
    ).json()

    response = client.post(
        f"/api/plans/{plan['id']}/environment",
        json={"branch": "agent/20260101-abc123"},
    )

    assert response.status_code == 200
    environment = response.json()
    assert environment["request"]["environment"] == "agent-20260101-abc123"
    assert environment["request"]["namespace"] == "hello-world-agent-20260101-abc123"
    assert environment["request"]["live_url_host"] == (
        "app-agent-20260101-abc123.example.com"
    )


def test_the_environment_of_a_change_that_stays_local_is_refused(tmp_path, sample_app):
    """A change that never left the machine has no branch to deploy."""
    app = create_app()
    client = TestClient(app)
    plan = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(sample_app), "branch": "main"},
            "service_name": "hello-world",
            "namespace": "apps",
            "target": "local",
        },
    ).json()

    response = client.post(
        f"/api/plans/{plan['id']}/environment",
        json={"branch": "agent/20260101-abc123"},
    )

    assert response.status_code == 400
    assert "working copy" in response.json()["detail"]


def test_a_deployment_names_the_plan_it_deploys(tmp_path, sample_app):
    """A deployment of an environment does not take the last plan."""
    app = create_app()
    client = TestClient(app)
    client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(sample_app), "branch": "main"},
            "service_name": "hello-world",
            "namespace": "apps",
            "target": "local",
        },
    )

    unknown = client.post("/api/jobs", json={"approver": "cavin", "plan_id": "nothing"})

    assert unknown.status_code == 404
    assert "unknown plan" in unknown.json()["detail"]
