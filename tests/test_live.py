"""Tests for the address the agent hands over after a deployment.

The agent returns an address that works, so it waits for the application to
answer before it reports the deployment as done, and it says so when the
application does not answer.
"""

from __future__ import annotations

import json

from deploy_agent.cli import main
from deploy_agent.live import wait_for_url
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog

from conftest import FakeAzureDevOps, FakeKubernetes
from test_local_loop import FakeKubernetes as LocalCluster, _plan, _successful_steps
from test_orchestrator import _request


def _response(status: int):
    return type("Response", (), {"status_code": status})()


def test_the_address_is_live_when_the_workload_answers(monkeypatch):
    monkeypatch.setattr(
        "deploy_agent.live.httpx.get",
        lambda url, **kwargs: _response(200),
    )

    ok, reason = wait_for_url("http://localhost:8080", timeout=1)

    assert ok is True
    assert "answered" in reason


def test_the_address_is_not_live_when_the_workload_refuses(monkeypatch):
    def refuse(url, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr("deploy_agent.live.httpx.get", refuse)

    ok, reason = wait_for_url("http://localhost:8080", timeout=1)

    assert ok is False
    assert "connection refused" in reason


def test_a_server_error_is_not_an_answer(monkeypatch):
    monkeypatch.setattr(
        "deploy_agent.live.httpx.get",
        lambda url, **kwargs: _response(503),
    )

    ok, reason = wait_for_url("http://localhost:8080", timeout=1)

    assert ok is False
    assert "503" in reason


def test_the_local_deployment_hands_over_an_address_that_works(
    monkeypatch, tmp_path, capsys
):
    """The agent opens the tunnel and waits for the application."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", LocalCluster)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    job_path = tmp_path / "job.json"
    capsys.readouterr()

    exit_code = main(
        [
            "local-deploy",
            "--plan",
            plan_path,
            "--cluster",
            "kind-deploy-agent",
            "--output",
            str(job_path),
        ]
    )

    job = json.loads(job_path.read_text(encoding="utf-8"))
    assert exit_code == 0
    assert job["live_url"].startswith("http://localhost:")
    assert job["extra"]["live_url_verified"] is True
    assert job["extra"]["port_forward_pid"] == 4321
    assert job["findings"] == []
    assert "answers at" in capsys.readouterr().out


def test_the_local_deployment_says_when_the_workload_does_not_answer(
    monkeypatch, tmp_path, capsys
):
    """An address that does not answer is never handed over as if it did."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", LocalCluster)
    monkeypatch.setattr(
        "deploy_agent.orchestrator.wait_for_url",
        lambda url, timeout=60.0, interval=1.0: (False, "ConnectError: refused"),
    )
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    job_path = tmp_path / "job.json"
    capsys.readouterr()

    main(
        [
            "local-deploy",
            "--plan",
            plan_path,
            "--cluster",
            "kind-deploy-agent",
            "--output",
            str(job_path),
        ]
    )

    job = json.loads(job_path.read_text(encoding="utf-8"))
    assert job["extra"]["live_url_verified"] is False
    assert job["findings"][0]["signature"] == "live_url_not_live"
    assert "does not answer" in job["findings"][0]["summary"]
    assert "does not answer yet" in capsys.readouterr().out


def test_the_cloud_path_confirms_the_address_after_the_run(
    settings, sample_app, tmp_path, monkeypatch
):
    """The pipeline may succeed while the ingress answers a moment later."""
    agent = DeploymentAgent(
        settings,
        ado=FakeAzureDevOps(),
        kube=FakeKubernetes(),
        audit=AuditLog(path=tmp_path / "audit.log"),
    )
    plan = agent.plan(_request(sample_app))
    job = agent.execute(plan, "cavin.otieno")

    monkeypatch.setattr(
        "deploy_agent.orchestrator.wait_for_url",
        lambda url, timeout=60.0, interval=1.0: (True, "the workload answered with 200"),
    )
    job = agent.wait_for_build(job, timeout=5, interval=0)

    assert job.status == "deployed"
    assert job.live_url
    assert job.extra["live_url_verified"] is True
    assert job.findings == []


def test_the_cloud_path_reports_an_address_that_does_not_answer(
    settings, sample_app, tmp_path, monkeypatch
):
    agent = DeploymentAgent(
        settings,
        ado=FakeAzureDevOps(),
        kube=FakeKubernetes(),
        audit=AuditLog(path=tmp_path / "audit.log"),
    )
    plan = agent.plan(_request(sample_app))
    job = agent.execute(plan, "cavin.otieno")

    monkeypatch.setattr(
        "deploy_agent.orchestrator.wait_for_url",
        lambda url, timeout=60.0, interval=1.0: (False, "ConnectError: refused"),
    )
    job = agent.wait_for_build(job, timeout=5, interval=0)

    assert job.status == "deployed"
    assert job.extra["live_url_verified"] is False
    assert any(finding.signature == "live_url_not_live" for finding in job.findings)

