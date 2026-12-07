"""Tests for the connectivity probe of the advisory model.

The probe proves that the endpoint answers before a cluster exists. It
carries no repository content and no cluster data, it changes nothing, and
the key never reaches the output.
"""

from __future__ import annotations

import json

import httpx

from deploy_agent.cli import _model_check, main
from deploy_agent.config import Settings
from deploy_agent.integrations.llm import LLMClient
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog

AZURE_ENV = {
    "AZURE_OPENAI_API_BASE": "https://example.openai.azure.com",
    "AZURE_OPENAI_API_KEY": "azure-key",
    "AZURE_OPENAI_API_VERSION": "2025-01-01-preview",
    "AZURE_OPENAI_DEPLOYMENT_NAME": "gpt-4.1",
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
        json={"choices": [{"message": {"content": '{"status": "ok"}'}}]},
    )


def test_the_probe_reports_the_answer(tmp_path, capsys):
    settings, agent = _agent(tmp_path, _answer)

    code = _model_check(settings, agent)

    output = capsys.readouterr().out
    assert code == 0
    assert "the endpoint answered" in output
    assert "azure" in output


def test_the_probe_never_prints_the_key(tmp_path, capsys):
    settings, agent = _agent(tmp_path, _answer)

    _model_check(settings, agent)

    output = capsys.readouterr().out
    assert "azure-key" not in output


def test_the_probe_sends_no_repository_content(tmp_path):
    """The probe carries the fixed prompt and nothing of a repository."""
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return _answer(request)

    settings, agent = _agent(tmp_path, handler)
    _model_check(settings, agent)

    assert seen["url"] == (
        "https://example.openai.azure.com/openai/deployments/gpt-4.1"
        "/chat/completions?api-version=2025-01-01-preview"
    )
    body = seen["body"]
    assert body["messages"][0]["role"] == "system"
    assert "repository content" in body["messages"][0]["content"]
    assert "probe" in body["messages"][1]["content"]


def test_the_probe_reports_a_refused_call(tmp_path, capsys):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "denied"}})

    settings, agent = _agent(tmp_path, handler)

    code = _model_check(settings, agent)

    output = capsys.readouterr().out
    assert code == 1
    assert "did not answer" in output
    assert "HTTP 401" in output


def test_the_probe_refuses_when_the_model_is_off(tmp_path, capsys):
    settings = Settings.from_env({})
    agent = DeploymentAgent(settings, audit=AuditLog(path=tmp_path / "audit.log"))

    code = _model_check(settings, agent)

    output = capsys.readouterr().out
    assert code == 1
    assert "disabled" in output


def test_the_command_is_reachable_from_the_command_line(monkeypatch, tmp_path, capsys):
    """The command parses and reports the model that is turned off."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    for name in (
        "AZURE_OPENAI_API_KEY",
        "AZURE_OPENAI_API_BASE",
        "AZURE_OPENAI_API_VERSION",
        "AZURE_OPENAI_DEPLOYMENT_NAME",
        "LLM_PROVIDER",
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_DEPLOYMENT",
        "LLM_MODEL",
        "LLM_API_VERSION",
    ):
        monkeypatch.delenv(name, raising=False)

    code = main(["model-check"])

    output = capsys.readouterr().out
    assert code == 1
    assert "disabled" in output
