"""Tests for the preflight check of the local deployment."""

from __future__ import annotations

import json

from deploy_agent.cli import main


class UnreachableKubernetes:
    """A cluster that cannot be reached and has no context."""

    def __init__(self, settings=None, runner=None) -> None:
        pass

    def contexts(self) -> list[str]:
        return []

    def current_context(self) -> str:
        return ""

    def probe(self, args, context: str = "", namespace: str | None = None):
        return 1, "dial tcp 127.0.0.1:8080: connect: connection refused"

    def port_forward(
        self,
        service,
        namespace,
        local_port=8080,
        remote_port=80,
        context="",
    ):
        return 0, "kubectl is not installed"

def _plan(tmp_path) -> str:
    app = tmp_path / "app"
    app.mkdir()
    (app / "package.json").write_text(
        json.dumps({"name": "hello-world", "scripts": {"start": "node server.js"}}),
        encoding="utf-8",
    )
    (app / "server.js").write_text("console.log('hello');\n", encoding="utf-8")
    plan_path = tmp_path / "plan.json"
    main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--target",
            "local",
            "--service",
            "hello-world",
            "--output",
            str(plan_path),
        ]
    )
    return str(plan_path)


def test_a_missing_kubeconfig_is_reported_before_the_build(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", UnreachableKubernetes)
    plan_path = _plan(tmp_path)
    capsys.readouterr()

    exit_code = main(["local-deploy", "--plan", plan_path])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "no kubeconfig context was found" in captured.err
    assert "KUBECONFIG" in captured.err
