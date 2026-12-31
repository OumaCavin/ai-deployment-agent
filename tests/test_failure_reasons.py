"""Tests for the reasons the agent gives when something fails.

A failure the agent did not expect used to reach the operator as a bare
"Internal Server Error", and nobody can fix what nobody can read. The
reason is now in words, it carries no credential, and the attempt stays
in the history.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from deploy_agent.deployments import DeploymentLedger


def _plan(client, sample_app, target="local"):
    """Build a plan the portal may deploy."""
    response = client.post(
        "/api/plans",
        json={
            "repository": {
                "provider": "local",
                "url": str(sample_app),
                "branch": "main",
            },
            "service_name": "hello-world",
            "namespace": "apps",
            "target": target,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_a_deployment_that_fails_says_why(tmp_path, sample_app):
    """The operator reads the reason of the failure, not a status code."""
    app = create_app()
    client = TestClient(app)
    plan = _plan(client, sample_app)

    def refuse(plan, approver, **options):
        raise RuntimeError("the registry refused the image")

    app.state.agent.deploy_local = refuse

    response = client.post(
        "/api/jobs", json={"approver": "cavin.otieno", "plan_id": plan["id"]}
    )

    assert response.status_code == 500
    detail = response.json()["detail"]
    assert "Internal Server Error" not in detail
    assert "the deployment failed" in detail
    assert "RuntimeError" in detail
    assert "the registry refused the image" in detail


def test_the_reason_of_a_failure_carries_no_credential(tmp_path, sample_app, monkeypatch):
    """A credential never reaches the browser through a failure."""
    monkeypatch.setenv("AZURE_DEVOPS_PAT", "s3cret-pat-value-123456")
    app = create_app()
    client = TestClient(app)
    plan = _plan(client, sample_app)

    def refuse(plan, approver, **options):
        raise RuntimeError("the token s3cret-pat-value-123456 was refused")

    app.state.agent.deploy_local = refuse

    response = client.post(
        "/api/jobs", json={"approver": "cavin.otieno", "plan_id": plan["id"]}
    )

    detail = response.json()["detail"]
    assert "s3cret-pat-value-123456" not in detail
    assert "***redacted***" in detail


def test_the_failed_attempt_stays_in_the_history(tmp_path, sample_app):
    """The reader sees that the deployment failed, and why."""
    app = create_app()
    client = TestClient(app)
    plan = _plan(client, sample_app)

    def refuse(plan, approver, **options):
        raise RuntimeError("the registry refused the image")

    app.state.agent.deploy_local = refuse

    client.post("/api/jobs", json={"approver": "cavin.otieno", "plan_id": plan["id"]})

    history = client.get("/api/deployments").json()["deployments"]
    assert history, "the failed attempt was not kept"
    row = history[-1]
    assert row["status"] == "failed"
    assert "the registry refused the image" in row["error"]
    assert row["approver"] == "cavin.otieno"


def test_the_trail_keeps_the_failure(tmp_path, sample_app):
    """The trail records the attempt, with the reason of it."""
    app = create_app()
    client = TestClient(app)
    plan = _plan(client, sample_app)

    def refuse(plan, approver, **options):
        raise RuntimeError("the registry refused the image")

    app.state.agent.deploy_local = refuse

    client.post("/api/jobs", json={"approver": "cavin.otieno", "plan_id": plan["id"]})

    entries = [entry for entry in app.state.agent.audit.entries if entry["event"] == "deployment.failed"]
    assert entries, "the failure was not recorded"
    assert "the registry refused the image" in entries[-1]["reason"]


def test_a_configuration_problem_still_answers_with_its_hint(tmp_path, sample_app):
    """A refusal the agent expects keeps its own answer."""
    app = create_app()
    client = TestClient(app)
    plan = _plan(client, sample_app)

    from deploy_agent.errors import ConfigurationError

    def refuse(plan, approver, **options):
        raise ConfigurationError(
            "the registry is not configured",
            hint="Set AZURE_CONTAINER_REGISTRY_PASSWORD in the environment file.",
        )

    app.state.agent.deploy_local = refuse

    response = client.post(
        "/api/jobs", json={"approver": "cavin.otieno", "plan_id": plan["id"]}
    )

    assert response.status_code == 400
    body = response.json()
    assert "the registry is not configured" in body["detail"]
    # The hint travels in the package of the failure, so the portal can
    # show what to do about it.
    assert "AZURE_CONTAINER_REGISTRY_PASSWORD" in body["error"]["hint"]
    assert body["error"]["kind"] == "configuration"


def test_a_repository_that_cannot_be_read_answers_with_a_package(tmp_path, sample_app):
    """The plan of an unreachable repository comes packaged, not as a stack.

    The operator has to fix the address, the branch or the credential, so
    the answer names what went wrong and what to do about it.
    """
    from deploy_agent.repositories import RepositoryAccessError

    app = create_app()
    client = TestClient(app)

    def refuse(request, token=""):
        raise RepositoryAccessError(
            "github clone failed: warning: Could not find remote branch main"
        )

    app.state.agent.plan = refuse

    response = client.post(
        "/api/plans",
        json={
            "repository": {
                "provider": "github",
                "url": "https://github.com/team/app",
                "branch": "main",
            },
            "service_name": "app",
            "namespace": "apps",
        },
    )

    assert response.status_code == 400
    body = response.json()
    assert "Could not find remote branch main" in body["detail"]
    package = body["error"]
    assert package["kind"] == "repository"
    assert package["title"] == "The repository could not be read"
    assert "Could not find remote branch main" in package["reason"]
    assert "the branch has to exist on the remote" in package["hint"]
    assert "Traceback" not in package["detail"]


def test_an_unexpected_failure_anywhere_is_answered_in_words(tmp_path, monkeypatch):
    """The safety net: every endpoint answers a failure in words."""
    def refuse(*args, **kwargs):
        raise RuntimeError("the history could not be read")

    monkeypatch.setattr(DeploymentLedger, "list", refuse)
    app = create_app()
    client = TestClient(app, raise_server_exceptions=False)

    response = client.get("/api/deployments")

    assert response.status_code == 500
    detail = response.json()["detail"]
    assert "Internal Server Error" not in detail
    assert "RuntimeError" in detail
    assert "the history could not be read" in detail
