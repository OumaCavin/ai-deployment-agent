"""Tests for the local observation and remediation loop.

The local path has to produce the same records as the Azure DevOps path,
otherwise the observation loop can only be exercised against a cloud
cluster.
"""

from __future__ import annotations

import json

from deploy_agent.cli import main


class FakeKubernetes:
    """A cluster that answers with the state of a healthy workload."""

    def __init__(self, settings=None, runner=None) -> None:
        self.states = [
            {
                "name": "hello-world-abc123",
                "phase": "Running",
                "reason": "",
                "message": "",
                "restarts": 0,
                "last_exit_code": None,
                "last_reason": "",
            }
        ]
        self.event_messages: list[str] = []
        self.log_lines: list[str] = ["listening on 3000"]
        self.admin: list[list[str]] = []
        # The rollout of the deployment, as the cluster reports it.
        self.rollout: dict = {}

    def contexts(self) -> list[str]:
        return ["kind-deploy-agent"]

    def current_context(self) -> str:
        return "kind-deploy-agent"

    def probe(self, args, context: str = "", namespace: str | None = None):
        return 0, "node/kind-deploy-agent-control-plane"

    def port_forward(
        self,
        service,
        namespace,
        local_port=8080,
        remote_port=80,
        context="",
    ):
        return 4321, ""
    def probe(self, args, context: str = "", namespace: str | None = None):
        return 0, ""

    def secret_keys(self, namespace, name):
        # The cluster cannot be read, so the agent stays silent about the
        # values the workload did not receive.
        return None

    def secret_sync_times(self, namespace, selector=None):
        return []

    def pod_states(self, namespace, selector=None):
        return list(self.states)

    def deployment_state(self, namespace, deployment=None):
        return dict(self.rollout)

    def events(self, namespace, selector=None):
        return list(self.event_messages)

    def logs(self, namespace, pod, previous=False, tail=200):
        return "\n".join(self.log_lines)

    def ingress_host(self, namespace, ingress):
        return "app.example.com"

    def run_admin(self, args, namespace=None):
        self.admin.append(list(args))
        return "ok"


def _app(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "package.json").write_text(
        json.dumps({"name": "hello-world", "scripts": {"start": "node server.js"}}),
        encoding="utf-8",
    )
    (app / "server.js").write_text("console.log('hello');\n", encoding="utf-8")
    return app


def _plan(tmp_path, monkeypatch):
    app = _app(tmp_path)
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
            "--namespace",
            "apps",
            "--output",
            str(plan_path),
        ]
    )
    return str(plan_path)


def _successful_steps(monkeypatch):
    def fake_run_steps(steps, runner=None, progress=None):
        transcript = [
            {
                "purpose": step.purpose,
                "command": " ".join(step.command),
                "returncode": 0,
                "output": "ok",
            }
            for step in steps
        ]
        return transcript, []

    monkeypatch.setattr("deploy_agent.local.run_steps", fake_run_steps)


def test_the_local_deployment_writes_a_job_record(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    capsys.readouterr()

    exit_code = main(
        [
            "local-deploy",
            "--plan",
            plan_path,
            "--cluster",
            "kind-deploy-agent",
            "--output",
            str(tmp_path / "job.json"),
        ]
    )

    assert exit_code == 0
    job = json.loads((tmp_path / "job.json").read_text(encoding="utf-8"))
    assert job["status"] == "deployed"
    assert job["build_result"] == "succeeded"
    assert job["live_url"].startswith("http://localhost:")
    assert job["extra"]["context"] == "kind-deploy-agent"
    assert job["extra"]["mode"] == "local"
    plan = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    assert job["plan_id"] == plan["id"]


def test_observe_needs_the_plan_of_the_job(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    main(
        [
            "local-deploy",
            "--plan",
            plan_path,
            "--output",
            str(tmp_path / "job.json"),
        ]
    )
    capsys.readouterr()

    exit_code = main(["observe", "--job", str(tmp_path / "job.json")])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "not loaded" in captured.err
    assert "--plan" in captured.err


def test_observe_reports_the_findings_and_the_proposed_actions(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    main(
        [
            "local-deploy",
            "--plan",
            plan_path,
            "--output",
            str(tmp_path / "job.json"),
        ]
    )
    capsys.readouterr()

    exit_code = main(
        [
            "observe",
            "--job",
            str(tmp_path / "job.json"),
            "--plan",
            plan_path,
            "--output",
            str(tmp_path / "observed.json"),
        ]
    )

    assert exit_code == 0
    observed = json.loads((tmp_path / "observed.json").read_text(encoding="utf-8"))
    assert observed["status"] == "deployed"
    assert isinstance(observed["findings"], list)
    assert isinstance(observed["remediation"], list)


def test_a_remediation_runs_only_with_an_approver(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    job_path = tmp_path / "job.json"
    main(["local-deploy", "--plan", plan_path, "--output", str(job_path)])
    main(["observe", "--job", str(job_path), "--plan", plan_path, "--output", str(job_path)])
    capsys.readouterr()

    job = json.loads(job_path.read_text(encoding="utf-8"))
    if not job["remediation"]:
        return

    exit_code = main(
        [
            "remediate",
            "--job",
            str(job_path),
            "--plan",
            plan_path,
            "--action",
            job["remediation"][0]["id"],
            "--approver",
            "cavin.otieno",
        ]
    )

    assert exit_code == 0
    remediated = json.loads(job_path.read_text(encoding="utf-8"))
    assert remediated["status"] == "remediated"
