"""Tests for the two gaps the tour case exposed."""

from __future__ import annotations

import json
from pathlib import Path

from deploy_agent.config import Settings
from deploy_agent.detection import detect_stack
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.models import DeploymentRequest, RepositoryRef
from deploy_agent.security import AuditLog

from test_local_loop import FakeKubernetes, _plan, _successful_steps
from deploy_agent.cli import main


def _service_with_a_limiter(tmp_path: Path) -> Path:
    """A service whose health route sits behind a rate limiter."""
    root = tmp_path / "service"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps(
            {
                "name": "service",
                "scripts": {"start": "node server.js"},
                "dependencies": {"express": "^4.21.1", "express-rate-limit": "^7.1.5"},
            }
        ),
        encoding="utf-8",
    )
    (root / "server.js").write_text(
        "const express = require('express');\n"
        "const rateLimit = require('express-rate-limit');\n"
        "const app = express();\n"
        "const limiter = rateLimit({ windowMs: 900000, max: 100 });\n"
        "app.use('/api/', limiter);\n"
        "app.get('/api/health', (req, res) => res.json({ status: 'OK' }));\n"
        "app.listen(process.env.PORT || 3000);\n",
        encoding="utf-8",
    )
    return root


def test_a_rate_limiter_in_front_of_the_health_route_is_found(tmp_path):
    root = _service_with_a_limiter(tmp_path)
    files = [str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()]
    contents = {
        relative: (root / relative).read_text(encoding="utf-8")
        for relative in files
        if relative in {"package.json", "server.js"}
    }

    stack = detect_stack(files, contents)

    assert stack.health_path == "/api/health"
    assert stack.health_limiter == "/api/"


def test_the_plan_reports_the_limiter_in_front_of_the_health_route(tmp_path):
    root = _service_with_a_limiter(tmp_path)
    request = DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(root), branch="main"),
        service_name="service",
        namespace="apps",
    )
    agent = DeploymentAgent(
        Settings.from_env({}), audit=AuditLog(path=tmp_path / "audit.log")
    )

    plan = agent.plan(request)

    assert any(
        "behind the rate limiter" in finding for finding in plan.findings
    ), plan.findings


def test_the_record_says_why_the_plan_was_not_reviewed(monkeypatch, tmp_path, capsys):
    """A reader of a job record has to know why the review is missing."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("LLM_PROVIDER", "disabled")
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    capsys.readouterr()

    main(["local-deploy", "--plan", plan_path, "--output", str(tmp_path / "job.json")])

    job = json.loads((tmp_path / "job.json").read_text(encoding="utf-8"))
    assert job["extra"]["guidance"] == ""
    assert "LLM_PROVIDER" in job["extra"]["guidance_note"]
