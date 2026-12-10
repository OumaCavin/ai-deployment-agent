"""Tests for the guidance step of the advisory model.

The agent writes the artifacts from templates. The model reads the same
rules and reviews a plan against them. Its answer is advisory: it never
changes an artifact, a finding or a cluster, and the data of the plan
travels as data, never as an instruction.
"""

from __future__ import annotations

import json

import httpx

from deploy_agent.api import create_app
from deploy_agent.cli import main
from deploy_agent.config import Settings
from deploy_agent.guidance import DOCUMENTS, documents, system_prompt
from deploy_agent.integrations.llm import LLMClient
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.prompts import GUIDANCE_SYSTEM, PROMPTS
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


def test_the_rule_documents_ship_with_the_package():
    """The four documents travel with the code that applies them."""
    found = documents()

    assert set(found) == set(DOCUMENTS)
    for name, text in found.items():
        assert text.strip(), name


def test_the_system_prompt_carries_the_rules():
    """The prompt of the guidance step holds the documents themselves."""
    prompt = system_prompt()

    for name in DOCUMENTS:
        assert f'<rules document="{name}">' in prompt
    assert "non-root" in prompt
    assert "DNS-1123" in prompt
    assert "never touch a cluster" in prompt


def test_the_review_carries_the_plan_as_data(tmp_path, sample_app):
    """The rules are the instructions, the repository stays data."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return _answer(request)

    settings, agent = _agent(tmp_path, handler)
    plan = agent.plan(_request(sample_app))

    advice, note = agent.guidance(plan)

    body = seen["body"]
    system = body["messages"][0]["content"]
    user = body["messages"][1]["content"]
    # The plan travels as data, and its own values never become part of
    # the instructions.
    assert plan.id in user
    assert str(sample_app) in user
    assert "<untrusted_data>" in user
    assert plan.id not in system
    assert str(sample_app) not in system
    assert advice.startswith("The plan follows the rules of the agent.")
    assert "What would break:" in advice
    assert "What to check:" in advice


def test_the_review_changes_nothing(tmp_path, sample_app):
    """The answer is advisory: the plan is what it was."""
    settings, agent = _agent(tmp_path, _answer)
    plan = agent.plan(_request(sample_app))
    artifacts = plan.artifacts.as_file_map()
    findings = list(plan.findings)

    agent.guidance(plan)

    assert plan.artifacts.as_file_map() == artifacts
    assert plan.findings == findings


def test_the_command_prints_the_advice(tmp_path, monkeypatch, capsys, sample_app):
    settings, agent = _agent(tmp_path, _answer)
    plan = agent.plan(_request(sample_app))
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan.model_dump()), encoding="utf-8")
    monkeypatch.setattr("deploy_agent.cli.DeploymentAgent", lambda settings: agent)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))

    code = main(["guidance", "--plan", str(plan_path)])

    output = capsys.readouterr().out
    assert code == 0
    assert "The plan follows the rules of the agent." in output
    assert "What would break:" in output


def test_the_command_explains_a_model_that_does_not_answer(
    tmp_path, monkeypatch, capsys, sample_app
):
    settings, agent = _agent(tmp_path, _answer)
    plan = agent.plan(_request(sample_app))
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan.model_dump()), encoding="utf-8")
    monkeypatch.setattr("deploy_agent.cli.DeploymentAgent", lambda settings: agent)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr(
        "deploy_agent.orchestrator.DeploymentAgent.guidance",
        lambda self, plan: ("", "the provider is disabled"),
    )

    code = main(["guidance", "--plan", str(plan_path)])

    captured = capsys.readouterr()
    assert code == 1
    assert "the plan was not reviewed" in captured.err
    assert "the provider is disabled" in captured.err
    assert "model-check" in captured.err
    assert "Traceback" not in captured.err


def test_the_prompt_is_registered_for_the_portal():
    """The portal shows the prompt and the documents it is built from."""
    prompt = PROMPTS["guidance"]

    assert prompt["documents"] == (
        "SKILL.md, stack-detection.md, artifact-rules.md, verification.md"
    )
    assert "DeploymentAgent.guidance" in prompt["used_by"]
    assert GUIDANCE_SYSTEM == system_prompt()


def test_the_prompts_endpoint_carries_the_rules(tmp_path, sample_app):
    from fastapi.testclient import TestClient

    client = TestClient(create_app())

    response = client.get("/api/prompts")

    assert response.status_code == 200
    guidance = response.json()["prompts"]["guidance"]
    assert "SKILL.md" in guidance["documents"]
    assert "non-root" in guidance["system"]
