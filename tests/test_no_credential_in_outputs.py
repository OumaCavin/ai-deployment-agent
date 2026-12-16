"""Tests that no credential of the agent reaches an output.

A credential is read from the environment and it is used for one thing.
It may not reach the audit trail, the history, the plan, the job record,
the artifacts, the terminal, the portal or the arguments of a process,
and it may not be committed to the repository.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from deploy_agent.api import create_app
from deploy_agent.config import BitbucketSettings, Settings
from deploy_agent.deployments import DeploymentLedger
from deploy_agent.integrations.bitbucket import BitbucketClient
from deploy_agent.integrations.git import clone
from deploy_agent.models import DeploymentJob, DeploymentRequest, RepositoryRef
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "ATATT3xQe7Km9Rt2Zp4Lb6Nc8Vf0Yd1Hs5Gw7Jq0Xn3M"


def _request(folder: Path) -> DeploymentRequest:
    """Return a request of a folder on this machine."""
    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(folder), branch="main"),
        service_name="hello-world",
        namespace="apps",
        target="local",
    )


def test_a_clone_failure_carries_no_credential(tmp_path):
    """A failure of the clone names the reason, never the credential."""
    settings = BitbucketSettings(
        workspace="oumacavin",
        repository="hello-world",
        username="x-bitbucket-api-token-auth",
        app_password=TOKEN,
    )

    def runner(command, **kwargs):
        return subprocess.CompletedProcess(
            list(command),
            1,
            stdout="",
            stderr="fatal: the token " + TOKEN + " was refused",
        )

    client = BitbucketClient(settings, runner=runner)

    with pytest.raises(RuntimeError) as failure:
        client.clone_repository("main", tmp_path / "clone")

    assert TOKEN not in str(failure.value)
    assert "***redacted***" in str(failure.value)


def test_the_arguments_of_a_process_carry_no_credential(tmp_path):
    """The credential of the clone travels in the environment alone."""
    captured: dict = {}

    def runner(command, capture_output=False, text=False, check=False, env=None, cwd=None):
        captured["command"] = list(command)
        captured["env"] = dict(env or {})
        return subprocess.CompletedProcess(list(command), 0, stdout="", stderr="")

    clone(
        "https://bitbucket.org/oumacavin/hello-world.git",
        "main",
        tmp_path / "checkout",
        username="x-bitbucket-api-token-auth",
        token=TOKEN,
        runner=runner,
    )

    assert TOKEN not in " ".join(captured["command"])
    assert captured["env"]["DEPLOY_AGENT_GIT_TOKEN"] == TOKEN


def test_the_trail_and_the_history_carry_no_credential(tmp_path, sample_app, monkeypatch):
    """The audit trail and the ledger name the source, never the token."""
    monkeypatch.setenv("BITBUCKET_APP_PASSWORD", TOKEN)
    monkeypatch.setenv("BITBUCKET_USERNAME", "x-bitbucket-api-token-auth")
    settings = Settings.from_env()
    audit = AuditLog(path=tmp_path / "audit" / "agent.log")
    ledger = DeploymentLedger(str(tmp_path / "state" / "deployments.jsonl"))
    agent = DeploymentAgent(settings, audit=audit, ledger=ledger)

    plan = agent.plan(_request(sample_app))
    agent.register_plan(plan)
    agent.record_job(
        DeploymentJob(
            id="job1",
            plan_id=plan.id,
            status="deployed",
            approved_by="cavin.otieno",
        )
    )

    for path in (audit.path, ledger.path):
        content = path.read_text(encoding="utf-8")
        assert TOKEN not in content
        assert "hello-world" in content


def test_the_plan_and_its_artifacts_carry_no_credential(tmp_path, sample_app, monkeypatch):
    """A plan is written to disk and reviewed, so it holds no credential."""
    monkeypatch.setenv("BITBUCKET_APP_PASSWORD", TOKEN)
    settings = Settings.from_env()
    audit = AuditLog(path=tmp_path / "audit" / "agent.log")
    ledger = DeploymentLedger(str(tmp_path / "state" / "deployments.jsonl"))
    agent = DeploymentAgent(settings, audit=audit, ledger=ledger)

    plan = agent.plan(_request(sample_app))
    written = tmp_path / "plan.json"
    written.write_text(json.dumps(plan.model_dump(), indent=2), encoding="utf-8")

    assert TOKEN not in written.read_text(encoding="utf-8")
    for name, content in plan.artifacts.as_file_map().items():
        assert TOKEN not in content, name


def test_the_terminal_carries_no_credential(tmp_path, sample_app, monkeypatch, capsys):
    """The report of the agent names what it found, never the value."""
    monkeypatch.setenv("BITBUCKET_APP_PASSWORD", TOKEN)
    monkeypatch.setenv("AZURE_DEVOPS_PAT", TOKEN)
    monkeypatch.setenv("DEPLOY_AGENT_PORTAL_TOKEN", TOKEN)
    from deploy_agent.cli import main

    assert main(["doctor"]) == 0
    printed = capsys.readouterr()

    assert TOKEN not in printed.out
    assert TOKEN not in printed.err
    assert "token present" in printed.out


def test_the_portal_carries_no_credential(tmp_path, sample_app, monkeypatch):
    """The answer of the portal and the record of the job hold no token."""
    monkeypatch.setenv("BITBUCKET_APP_PASSWORD", TOKEN)
    settings = Settings.from_env()
    audit = AuditLog(path=tmp_path / "audit" / "agent.log")
    ledger = DeploymentLedger(str(tmp_path / "state" / "deployments.jsonl"))
    agent = DeploymentAgent(settings, audit=audit, ledger=ledger)
    from fastapi.testclient import TestClient

    client = TestClient(create_app(settings, agent))

    answer = client.post(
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
        },
    )

    assert answer.status_code == 200
    assert TOKEN not in answer.text
    assert "hello-world" in answer.text


def test_the_hygiene_check_reports_a_leaked_credential(tmp_path, monkeypatch):
    """The check names the file and the variable, never the value."""
    monkeypatch.setenv("BITBUCKET_APP_PASSWORD", TOKEN)
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / "config.py").write_text("token = '" + TOKEN + "'\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repository, check=False)
    subprocess.run(["git", "add", "config.py"], cwd=repository, check=False)

    sys.path.insert(0, str(ROOT / "scripts"))
    import importlib

    hygiene = importlib.import_module("check_repo_hygiene")

    problems = hygiene.check_credentials(repository)

    assert problems, "the leak was not reported"
    assert TOKEN not in " ".join(problems)
    assert "BITBUCKET_APP_PASSWORD" in problems[0]
