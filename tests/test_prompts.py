"""Tests for the instructions the operator adds to a deployment.

The predefined prompts are reviewed code and never change. The operator
may add an instruction to one deployment, and it travels with the plan,
so the same repository and the same inputs generate the same advice.
"""

from __future__ import annotations

import json

import httpx
from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from deploy_agent.cli import main
from deploy_agent.config import Settings
from deploy_agent.integrations.llm import LLMClient
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.prompts import PROMPTS, extra_instruction
from deploy_agent.security import AuditLog

from test_orchestrator import _request

AZURE_ENV = {
    "AZURE_OPENAI_API_BASE": "https://example.openai.azure.com",
    "AZURE_OPENAI_API_KEY": "azure-key",
    "AZURE_OPENAI_API_VERSION": "2025-01-05-preview",
    "AZURE_OPENAI_DEPLOYMENT_NAME": "gpt-4.1",
}

ANSWER = {
    "summary": "The plan follows the rules of the agent.",
    "risks": ["The build context carries the environment file of the repository."],
    "checks": ["Check that the health route answers before the rollout."],
}

SUGGESTION_ANSWER = {
    "suggestions": [
        {
            "action": "restart_rollout",
            "confidence": "medium",
            "reason": "the rollout failed",
        }
    ]
}


def _agent(tmp_path, handler):
    """Build an agent whose model call goes to a fake endpoint."""
    settings = Settings.from_env(AZURE_ENV)
    client = LLMClient(
        settings.llm, client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    return settings, DeploymentAgent(
        settings, llm=client, audit=AuditLog(path=tmp_path / "audit.log")
    )


def _answer(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": json.dumps(ANSWER)}}]},
    )


def _plan(client: TestClient, app, sample_app, **extra):
    """Create a plan of the local path and return its answer."""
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
            "target": "local",
            **extra,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_the_predefined_prompts_are_never_changed():
    """The prompts of the agent are reviewed code."""
    assert set(PROMPTS) == {"troubleshooting", "connectivity", "suggestion", "guidance"}
    for name, prompt in PROMPTS.items():
        assert prompt["system"].strip(), name
        assert prompt["instruction"].strip(), name


def test_no_instruction_carries_nothing():
    """A deployment without an instruction adds nothing to the prompt."""
    assert extra_instruction([]) == ""
    assert extra_instruction(["   "]) == ""


def test_the_instruction_follows_the_instruction_of_the_step():
    """The instruction of the operator is part of the instruction."""
    text = extra_instruction(["always name the health route", "  ", "name the registry"])

    assert "always name the health route" in text
    assert "name the registry" in text
    assert text.count("- ") == 2


def test_the_portal_adds_an_instruction_to_the_deployment(tmp_path, sample_app):
    """The instruction becomes an input of the plan."""
    app = create_app(settings=Settings.from_env({"DEPLOY_AGENT_WORK_DIR": str(tmp_path)}))
    client = TestClient(app)
    plan = _plan(client, app, sample_app)

    answer = client.post(
        f"/api/plans/{plan['id']}/prompt",
        json={"text": "always name the health route in the review"},
    )

    assert answer.status_code == 200
    body = answer.json()
    assert body["extra_prompts"] == ["always name the health route in the review"]
    stored = client.get(f"/api/plans/{plan['id']}/repository-change")
    assert stored.status_code == 200


def test_an_empty_instruction_is_refused(tmp_path, sample_app):
    """An instruction that says nothing is refused."""
    app = create_app(settings=Settings.from_env({"DEPLOY_AGENT_WORK_DIR": str(tmp_path)}))
    client = TestClient(app)
    plan = _plan(client, app, sample_app)

    answer = client.post(f"/api/plans/{plan['id']}/prompt", json={"text": "   "})

    assert answer.status_code == 400


def test_the_instruction_reaches_the_model(tmp_path, sample_app):
    """The model reads the instruction of the deployment."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return _answer(request)

    _settings, agent = _agent(tmp_path, handler)
    request = _request(sample_app)
    request.extra_prompts.append("always name the health route in the review")
    plan = agent.plan(request)

    advice, _note = agent.guidance(plan)

    assert advice
    instruction = seen["body"]["messages"][-1]["content"]
    assert "always name the health route in the review" in instruction


def test_the_plan_of_the_machine_path_carries_no_pipeline(tmp_path, sample_app):
    """A machine holds no pipeline, so the plan carries no connection."""
    app = create_app(settings=Settings.from_env({"DEPLOY_AGENT_WORK_DIR": str(tmp_path)}))
    client = TestClient(app)

    plan = _plan(client, app, sample_app, target="vm")

    assert plan["request"]["target"] == "vm"
    assert plan["request"]["kubeconfig"] == ""
    assert plan["request"]["context"] == ""
    assert plan["request"]["workspace_repository"] is None
    assert plan["request"]["service_connections"] == {
        "source": "",
        "registry": "",
        "cluster": "",
    }


def test_the_plan_of_the_cloud_path_keeps_the_workspace(tmp_path, sample_app):
    """The cloud path publishes the artifacts and the pipeline reads them."""
    app = create_app(settings=Settings.from_env({"DEPLOY_AGENT_WORK_DIR": str(tmp_path)}))
    client = TestClient(app)

    plan = _plan(
        client,
        app,
        sample_app,
        target="cloud",
        workspace_repository={
            "provider": "local",
            "url": "oumacavin/deployment-workspace",
            "branch": "main",
        },
        kubeconfig="/home/cavin/.kube/config",
        context="kind-kind-deploy-agent",
    )

    assert plan["request"]["workspace_repository"]["url"] == (
        "oumacavin/deployment-workspace"
    )
    assert plan["request"]["kubeconfig"] == "/home/cavin/.kube/config"
    assert plan["request"]["context"] == "kind-kind-deploy-agent"
    assert plan["request"]["service_connections"]["source"] != ""


def test_the_command_adds_the_instruction_to_the_plan_file(tmp_path, sample_app, capsys):
    """The plan file carries the instruction of the deployment."""
    plan_path = tmp_path / "plan.json"
    main(
        [
            "plan",
            "--repo",
            str(sample_app),
            "--provider",
            "local",
            "--service",
            "hello-world",
            "--namespace",
            "apps",
            "--target",
            "local",
            "--output",
            str(plan_path),
        ]
    )

    exit_code = main(
        [
            "prompt-add",
            "--plan",
            str(plan_path),
            "--text",
            "always name the health route in the review",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "always name the health route" in output
    stored = json.loads(plan_path.read_text(encoding="utf-8"))
    assert stored["request"]["extra_prompts"] == [
        "always name the health route in the review"
    ]


def test_the_command_shows_the_prompts(tmp_path, sample_app, capsys):
    """The operator reads the prompts and the instructions of a deployment."""
    exit_code = main(["prompt-show"])

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "guidance" in output

    plan_path = tmp_path / "plan.json"
    main(
        [
            "plan",
            "--repo",
            str(sample_app),
            "--provider",
            "local",
            "--service",
            "hello-world",
            "--namespace",
            "apps",
            "--target",
            "local",
            "--output",
            str(plan_path),
        ]
    )

    main(["prompt-show", "--plan", str(plan_path)])

    output = capsys.readouterr().out
    assert "no instruction of its own" in output

    main(
        [
            "prompt-add",
            "--plan",
            str(plan_path),
            "--text",
            "always name the health route",
        ]
    )
    capsys.readouterr()

    main(["prompt-show", "--plan", str(plan_path)])

    output = capsys.readouterr().out
    assert "always name the health route" in output
