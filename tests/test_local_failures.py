"""Tests for the failures of a local deployment.

The observation loop exists to explain a deployment that did not become
healthy, so a failed deployment still has to produce a job record.
"""

from __future__ import annotations

import json
import subprocess

from deploy_agent.cli import main
from deploy_agent.local import local_steps, run_steps

from test_local_loop import FakeKubernetes, _plan, _successful_steps


def _failing_rollout(monkeypatch):
    """A rollout that never completes."""

    def fake_run_steps(steps, runner=None, progress=None):
        transcript = []
        failures = []
        for step in steps:
            failed = step.purpose == "wait for the rollout"
            transcript.append(
                {
                    "purpose": step.purpose,
                    "command": " ".join(step.command),
                    "returncode": 1 if failed else 0,
                    "output": (
                        "error: deployment exceeded its progress deadline"
                        if failed
                        else "ok"
                    ),
                }
            )
            if failed:
                failures.append(f"{step.purpose}: the rollout did not complete")
        return transcript, failures

    monkeypatch.setattr("deploy_agent.local.run_steps", fake_run_steps)


def test_an_existing_namespace_is_not_a_failure(tmp_path):
    def runner(command, **kwargs):
        return subprocess.CompletedProcess(
            command,
            1,
            "",
            'Error from server (AlreadyExists): namespaces "apps" already exists',
        )

    steps = local_steps(
        image="hello-world:tag",
        source_root=tmp_path,
        dockerfile=tmp_path / "Dockerfile",
        manifests=tmp_path / "k8s",
        namespace="apps",
        service="hello-world",
        cluster="kind-deploy-agent",
    )

    transcript, failures = run_steps([steps[2]], runner=runner)

    assert failures == []
    assert transcript[0]["returncode"] == 0


def test_an_existing_namespace_is_not_a_failure_in_any_wording(tmp_path):
    """kubectl words the same outcome in more than one way."""

    def runner(command, **kwargs):
        return subprocess.CompletedProcess(
            command, 1, "", "namespace/default_t2 already exists"
        )

    steps = local_steps(
        image="hello-world:tag",
        source_root=tmp_path,
        dockerfile=tmp_path / "Dockerfile",
        manifests=tmp_path / "k8s",
        namespace="default_t2",
        service="hello-world",
        cluster="kind-deploy-agent",
    )

    transcript, failures = run_steps([steps[2]], runner=runner)

    assert failures == []
    assert transcript[0]["returncode"] == 0


def test_a_failed_deployment_still_writes_the_job(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _failing_rollout(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    job_path = tmp_path / "job.json"
    capsys.readouterr()

    exit_code = main(
        ["local-deploy", "--plan", plan_path, "--cluster", "kind-deploy-agent", "--output", str(job_path)]
    )

    assert exit_code == 1
    job = json.loads(job_path.read_text(encoding="utf-8"))
    assert job["status"] == "failed"
    assert job["build_result"] == "failed"
    # A deployment that failed carries no address: the agent hands over an
    # address only when the workload answers on it.
    assert job["live_url"] == ""


def test_the_observation_keeps_the_local_url(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    job_path = tmp_path / "job.json"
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
    capsys.readouterr()

    main(["observe", "--job", str(job_path), "--plan", plan_path, "--output", str(job_path)])

    observed = json.loads(job_path.read_text(encoding="utf-8"))
    assert observed["live_url"].startswith("http://localhost:")


def test_a_failed_deployment_is_reviewed_by_the_model(monkeypatch, tmp_path, capsys):
    """The plan behind a failed deployment is reviewed as well.

    The review is what a reader wants when a deployment fails: the plan
    is what the deployment was built from, so the review says what it
    missed.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _failing_rollout(monkeypatch)
    reviewed: list[str] = []

    def fake_guidance(self, plan):
        reviewed.append(plan.id)
        return ("the plan misses a value the application reads at startup", "")

    monkeypatch.setattr(
        "deploy_agent.orchestrator.DeploymentAgent.guidance", fake_guidance
    )
    plan_path = _plan(tmp_path, monkeypatch)
    job_path = tmp_path / "job.json"
    capsys.readouterr()

    main(
        ["local-deploy", "--plan", plan_path, "--cluster", "kind-deploy-agent", "--output", str(job_path)]
    )

    job = json.loads(job_path.read_text(encoding="utf-8"))
    assert job["status"] == "failed"
    assert reviewed, "the plan of a failed deployment was not reviewed"
    assert job["extra"]["guidance"] == "the plan misses a value the application reads at startup"
