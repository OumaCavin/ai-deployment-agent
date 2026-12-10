"""Tests for the recommended next step.

The agent builds the steps it may take and the model only ranks them.
A step the agent does not know is never carried, and a step that acts on
the repository is never applied by the agent.
"""

from __future__ import annotations

import json

import httpx
from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from deploy_agent.config import Settings
from deploy_agent.integrations.kubernetes import KubernetesError
from deploy_agent.integrations.llm import LLMClient
from deploy_agent.models import DeploymentRequest, Finding, RepositoryRef
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog

from test_orchestrator import _request

AZURE_ENV = {
    "AZURE_OPENAI_API_BASE": "https://example.openai.azure.com",
    "AZURE_OPENAI_API_KEY": "azure-key",
    "AZURE_OPENAI_API_VERSION": "2025-01-05-preview",
    "AZURE_OPENAI_DEPLOYMENT_NAME": "gpt-4.1",
}


def _app(tmp_path):
    """An application that reads values and requires a module it does not declare."""
    root = tmp_path / "tour"
    root.mkdir()
    (root / "package.json").write_text(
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
    (root / "server.js").write_text(
        "const express = require('express');\n"
        "const { createClient } = require('@supabase/supabase-js');\n"
        "const supabase = createClient(process.env.SUPABASE_URL, process.env.SUPABASE_SERVICE_KEY);\n"
        "const stripe = process.env.STRIPE_SECRET_KEY;\n"
        "const app = express();\n"
        "app.get('/api/health', (request, response) => response.json({ ok: true }));\n"
        "app.listen(process.env.PORT || 3000);\n",
        encoding="utf-8",
    )
    return root


def _agent(tmp_path, handler=None):
    """Build an agent, with a model that answers when a handler is given."""
    settings = Settings.from_env(AZURE_ENV)
    client = LLMClient(
        settings.llm, client=httpx.Client(transport=httpx.MockTransport(handler or _answer))
    )
    return DeploymentAgent(
        settings, llm=client, audit=AuditLog(path=tmp_path / "audit.log")
    )


class FakeCluster:
    """A cluster that accepts a secret and holds no key yet."""

    def __init__(self, settings=None) -> None:
        self.executed: list[list[str]] = []
        self.keys: list[str] = []

    def secret_keys(self, namespace, name):
        return list(self.keys)

    def run_admin(self, args, namespace=None):
        self.executed.append(list(args))
        return "secret/tour-values created"


def _answer(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": json.dumps({"suggestions": []})}}]},
    )


def _plan(agent, app):
    request = DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(app), branch="main"),
        service_name="tour",
        namespace="apps-tour",
        image_repository="tour",
    )
    plan = agent.plan(request)
    agent.register_plan(plan)
    return plan


def test_the_agent_offers_the_secret_of_the_startup_values(tmp_path):
    """The plan names the values, and the step creates the secret that holds them."""
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))

    options = agent.suggestion_options(plan)

    secrets = [option for option in options if option.kind == "secret"]
    assert len(secrets) == 1
    assert secrets[0].id == "create_secret"
    assert "tour-values" in secrets[0].title
    assert secrets[0].keys == ["STRIPE_SECRET_KEY", "SUPABASE_SERVICE_KEY", "SUPABASE_URL"]


def test_the_agent_offers_the_missing_module_with_its_command(tmp_path):
    """A module the manifest does not declare is a change in the repository."""
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))

    options = agent.suggestion_options(plan)

    repositories = [option for option in options if option.kind == "repository"]
    assert repositories
    assert repositories[0].id == "declare:@supabase/supabase-js"
    assert repositories[0].command == "npm install @supabase/supabase-js --save"


def test_the_agent_offers_the_cluster_step_of_an_open_finding(tmp_path):
    """A finding of the workload proposes a step that acts on the cluster."""
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))
    finding = Finding(
        id="CrashLoopBackOff",
        signature="crash-loop",
        summary="the container exits at once",
        proposed_actions=["rollout_undo"],
    )

    options = agent.suggestion_options(plan, [finding])

    clusters = [option for option in options if option.kind == "cluster"]
    assert len(clusters) == 1
    assert clusters[0].id == "CrashLoopBackOff-rollout_undo"
    assert clusters[0].action == "rollout_undo"


def test_a_step_that_was_taken_is_not_offered_again(tmp_path):
    """A finding that was applied proposes nothing."""
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))
    finding = Finding(
        id="CrashLoopBackOff",
        signature="crash-loop",
        summary="the container exits at once",
        proposed_actions=["rollout_undo"],
        status="applied",
    )

    options = agent.suggestion_options(plan, [finding])

    assert not [option for option in options if option.kind == "cluster"]


def test_the_model_may_only_reorder_the_steps(tmp_path):
    """A step the model names that the agent does not know is dropped."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "suggestions": [
                                        {
                                            "action": "create_secret",
                                            "confidence": "medium",
                                            "reason": "the workload needs the values",
                                        },
                                        {
                                            "action": "rm -rf /",
                                            "confidence": "high",
                                            "reason": "the model invented this step",
                                        },
                                    ]
                                }
                            )
                        }
                    }
                ]
            },
        )

    agent = _agent(tmp_path, handler)
    plan = _plan(agent, _app(tmp_path))

    ranked = agent.suggestion(plan)

    assert ranked[0].id == "create_secret"
    assert ranked[0].confidence == "medium"
    assert ranked[0].reason == "the workload needs the values"
    assert "rm -rf /" not in [option.id for option in ranked]
    # The steps the model did not name keep their place at the end.
    assert "declare:@supabase/supabase-js" in [option.id for option in ranked]


def test_the_model_is_optional(tmp_path):
    """Without a model the agent still knows the steps."""
    settings = Settings.from_env({})
    agent = DeploymentAgent(
        settings, audit=AuditLog(path=tmp_path / "audit.log")
    )
    plan = _plan(agent, _app(tmp_path))

    ranked = agent.suggestion(plan)

    assert [option.id for option in ranked] == [
        option.id for option in agent.suggestion_options(plan)
    ]


def test_the_portal_reads_the_recommendation_of_a_plan(tmp_path):
    """The portal asks the agent for the steps it may take."""
    app = create_app()
    client = TestClient(app)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(_app(tmp_path)), "branch": "main"},
            "service_name": "tour",
            "namespace": "apps-tour",
            "target": "local",
        },
    )
    assert response.status_code == 200
    plan_id = response.json()["id"]

    answer = client.post(f"/api/plans/{plan_id}/suggestion")

    assert answer.status_code == 200
    suggestions = answer.json()["suggestions"]
    kinds = {option["kind"] for option in suggestions}
    assert "secret" in kinds
    assert "repository" in kinds
    assert all(option["confidence"] in {"high", "medium", "low"} for option in suggestions)


def test_the_secret_is_created_and_the_values_stay_out_of_the_answer(monkeypatch, tmp_path):
    """The values reach the cluster and the answer names only the keys."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    app = create_app()
    client = TestClient(app)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(_app(tmp_path)), "branch": "main"},
            "service_name": "tour",
            "namespace": "apps-tour",
            "target": "local",
        },
    )
    plan_id = response.json()["id"]

    answer = client.post(
        f"/api/plans/{plan_id}/secret",
        json={
            "values": {"SUPABASE_URL": "https://example.supabase.co"},
            "approver": "cavin.otieno",
        },
    )

    assert answer.status_code == 200
    body = answer.json()
    assert body["secret"] == "tour-values"
    assert body["keys"] == ["SUPABASE_URL"]
    assert "SUPABASE_SERVICE_KEY" in body["absent"]
    assert "https://example.supabase.co" not in json.dumps(body)


def test_a_secret_without_an_approver_is_refused(monkeypatch, tmp_path):
    """The approver names the person who accepted the change."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    app = create_app()
    client = TestClient(app)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(_app(tmp_path)), "branch": "main"},
            "service_name": "tour",
            "namespace": "apps-tour",
            "target": "local",
        },
    )
    plan_id = response.json()["id"]

    answer = client.post(
        f"/api/plans/{plan_id}/secret",
        json={"values": {"SUPABASE_URL": "https://example.supabase.co"}, "approver": ""},
    )

    assert answer.status_code == 403

def test_the_log_names_the_keys_and_never_the_values(monkeypatch, tmp_path):
    """A value in the log would be a value in a file that is kept."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))

    agent.apply_secret(
        plan,
        {"SUPABASE_URL": "https://example.supabase.co"},
        "cavin.otieno",
    )

    log = (tmp_path / "audit.log").read_text(encoding="utf-8")
    assert "SUPABASE_URL" in log
    assert "https://example.supabase.co" not in log
    assert "secret.applied" in log


def test_the_portal_reads_the_recommendation_of_a_job(monkeypatch, tmp_path):
    """The steps of a job carry the identifier of the remediation action."""
    from test_portal_local import FakeCluster as LocalCluster
    from test_portal_local import _successful_steps

    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", LocalCluster)
    _successful_steps(monkeypatch)
    app = create_app()
    client = TestClient(app)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(_app(tmp_path)), "branch": "main"},
            "service_name": "tour",
            "namespace": "apps-tour",
            "target": "local",
        },
    )
    plan_id = response.json()["id"]
    job = client.post("/api/jobs", json={"approver": "cavin.otieno"}).json()

    answer = client.post(f"/api/jobs/{job['id']}/suggestion")

    assert answer.status_code == 200
    suggestions = answer.json()["suggestions"]
    assert suggestions
    assert any(option["kind"] == "secret" for option in suggestions)
    assert plan_id

class UnreachableCluster(FakeCluster):
    """A cluster that cannot be reached."""

    def secret_keys(self, namespace, name):
        raise OSError("kubectl is not installed")


def test_the_values_are_reported_even_when_the_cluster_is_out_of_reach(
    monkeypatch, tmp_path
):
    """The operator fills the values in, so the names are reported either way."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", UnreachableCluster)
    app = create_app()
    client = TestClient(app)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(_app(tmp_path)), "branch": "main"},
            "service_name": "tour",
            "namespace": "apps-tour",
            "target": "local",
        },
    )
    plan_id = response.json()["id"]

    answer = client.get(f"/api/plans/{plan_id}/secret")

    assert answer.status_code == 200
    body = answer.json()
    assert body["secret"] == "tour-values"
    assert "SUPABASE_URL" in body["required"]
    assert body["reachable"] is False

def test_the_secret_restarts_the_workload_so_the_pods_read_the_values(
    monkeypatch, tmp_path
):
    """A container reads the values of a secret when it starts."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))

    result = agent.apply_secret(
        plan,
        {"SUPABASE_URL": "https://example.supabase.co"},
        "cavin.otieno",
    )

    assert result["restarted"] is True
    calls = [
        " ".join(call)
        for call in agent.kubernetes.executed
        if "rollout" in " ".join(call)
    ]
    assert calls, "the workload was not restarted"
    assert "deployment/tour" in calls[0]


def test_a_workload_that_is_not_there_yet_needs_no_restart(monkeypatch, tmp_path):
    """The values are there when the workload starts."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))

    def refuse(arguments, namespace=None):
        if "rollout" in " ".join(arguments):
            raise KubernetesError("the deployment is not there")
        return "ok"

    agent.kubernetes.run_admin = refuse

    result = agent.apply_secret(
        plan,
        {"SUPABASE_URL": "https://example.supabase.co"},
        "cavin.otieno",
    )

    assert result["restarted"] is False


def test_a_remediation_needs_an_approver_that_is_not_blanks(tmp_path):
    """The name of a person is not a row of spaces."""
    import pytest

    from deploy_agent.models import DeploymentJob

    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))
    job = DeploymentJob(
        id="job1",
        plan_id=plan.id,
        status="failed",
        findings=[
            Finding(
                id="CrashLoopBackOff",
                signature="crash-loop",
                summary="the container exits at once",
                proposed_actions=["rollout_undo"],
            )
        ],
    )
    agent.propose_remediation(job)

    with pytest.raises(PermissionError):
        agent.remediate(job, "CrashLoopBackOff-rollout_undo", "   ")


def test_a_cause_in_the_repository_proposes_no_change_on_the_cluster():
    """No change on the cluster would fix a cause that lives in the code."""
    from deploy_agent.diagnosis import build_actions

    finding = Finding(
        id="missing_module",
        signature="missing-module",
        summary="the source requires a module the manifest does not declare",
        proposed_actions=["rollout_undo"],
        fix_scope="repository",
    )

    assert build_actions(finding, "apps", "tour", "tour") == []
