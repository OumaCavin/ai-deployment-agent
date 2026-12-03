"""Tests for the apply result and the remediation handover.

kubectl answers one line per applied resource, and the exit code alone does
not describe the result: a run that leaves a resource unchanged still leaves
a healthy cluster. The transcript has to keep both streams, and a
remediation has to be reachable without typing a hash by hand.
"""

from __future__ import annotations

import json
import subprocess

from deploy_agent.cli import main
from deploy_agent.local import apply_outcome, local_steps, run_steps
from deploy_agent.orchestrator import _without_namespace

from test_local_loop import FakeKubernetes, _plan, _successful_steps


class OomKubernetes(FakeKubernetes):
    """A cluster whose container was killed for using too much memory."""

    instances: list["OomKubernetes"] = []

    def __init__(self, settings=None, runner=None) -> None:
        super().__init__(settings, runner)
        self.states = [
            {
                "name": "hello-world-abc123",
                "phase": "Running",
                "reason": "",
                "message": "",
                "restarts": 7,
                "last_exit_code": 137,
                "last_reason": "OOMKilled",
            }
        ]
        OomKubernetes.instances.append(self)


def _steps(tmp_path):
    return local_steps(
        image="hello-world:tag",
        source_root=tmp_path,
        dockerfile=tmp_path / "Dockerfile",
        manifests=tmp_path / "k8s",
        namespace="apps",
        service="hello-world",
        cluster="kind-deploy-agent",
    )


def _apply_step(tmp_path):
    steps = _steps(tmp_path)
    return next(step for step in steps if step.purpose == "apply the manifests")


def test_an_unchanged_resource_is_not_a_failure(tmp_path):
    def runner(command, **kwargs):
        return subprocess.CompletedProcess(
            command,
            1,
            "deployment.apps/hello-world configured\nservice/hello-world unchanged",
            "",
        )

    transcript, failures = run_steps([_apply_step(tmp_path)], runner=runner)

    assert failures == []
    assert transcript[0]["returncode"] == 0
    assert transcript[0]["exit_code"] == 1


def test_a_real_apply_error_is_a_failure(tmp_path):
    def runner(command, **kwargs):
        return subprocess.CompletedProcess(
            command,
            1,
            "service/hello-world unchanged",
            'Error from server (Invalid): Deployment.apps "hello-world" is invalid',
        )

    transcript, failures = run_steps([_apply_step(tmp_path)], runner=runner)

    assert failures
    assert "Error from server" in failures[0]
    assert transcript[0]["returncode"] == 1


def test_the_transcript_keeps_both_streams(tmp_path):
    def runner(command, **kwargs):
        return subprocess.CompletedProcess(
            command, 0, "deployment.apps/hello-world configured", "a warning"
        )

    transcript, failures = run_steps([_apply_step(tmp_path)], runner=runner)

    assert failures == []
    assert transcript[0]["stdout"] == "deployment.apps/hello-world configured"
    assert transcript[0]["stderr"] == "a warning"


def test_the_apply_result_is_classified_by_what_the_cluster_answered():
    assert apply_outcome("service/hello-world unchanged", "") == "unchanged"
    assert apply_outcome("deployment.apps/hello-world configured", "") == "ok"
    assert (
        apply_outcome(
            "deployment.apps/hello-world configured\nservice/hello-world unchanged", ""
        )
        == "ok"
    )
    assert (
        apply_outcome(
            "", 'Error from server (Forbidden): deployments.apps is forbidden'
        )
        == "error"
    )
    assert apply_outcome("", "") == "ok"


def test_the_namespace_flag_is_not_sent_twice():
    arguments = _without_namespace(
        ["set", "resources", "deployment/hello-world", "-n", "apps", "--limits=memory=1Gi"]
    )
    assert arguments == [
        "set",
        "resources",
        "deployment/hello-world",
        "--limits=memory=1Gi",
    ]


def _observed_job(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("DEPLOY_AGENT_DRY_RUN", raising=False)
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", OomKubernetes)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    job_path = tmp_path / "job.json"
    main(["local-deploy", "--plan", plan_path, "--output", str(job_path)])
    capsys.readouterr()
    main(["observe", "--job", str(job_path), "--plan", plan_path, "--output", str(job_path)])
    capsys.readouterr()
    return plan_path, job_path


def test_the_observation_reports_the_memory_finding(tmp_path, monkeypatch, capsys):
    plan_path, job_path = _observed_job(tmp_path, monkeypatch, capsys)

    job = json.loads(job_path.read_text(encoding="utf-8"))

    assert [finding["signature"] for finding in job["findings"]] == ["out_of_memory"]
    assert job["remediation"]
    assert job["remediation"][0]["kind"] == "increase_memory_limit"
    assert job["remediation"][0]["id"].startswith("out_of_memory-")


def test_the_observation_prints_the_command_that_applies_the_action(
    tmp_path, monkeypatch, capsys
):
    plan_path, job_path = _observed_job(tmp_path, monkeypatch, capsys)

    capsys.readouterr()
    main(["observe", "--job", str(job_path), "--plan", plan_path, "--output", str(job_path)])

    captured = capsys.readouterr()
    assert "deploy-agent remediate --job" in captured.err
    assert "increase_memory_limit" in captured.err
    assert "--approver" in captured.err


def test_a_remediation_can_be_named_by_its_kind(tmp_path, monkeypatch, capsys):
    plan_path, job_path = _observed_job(tmp_path, monkeypatch, capsys)

    exit_code = main(
        [
            "remediate",
            "--job",
            str(job_path),
            "--plan",
            plan_path,
            "--action",
            "increase_memory_limit",
            "--approver",
            "cavin.otieno",
        ]
    )
    capsys.readouterr()

    assert exit_code == 0
    job = json.loads(job_path.read_text(encoding="utf-8"))
    assert job["status"] == "remediated"
    assert job["findings"][0]["status"] == "applied"
    executed = OomKubernetes.instances[-1].admin
    assert executed
    assert "-n" not in executed[-1]
    assert "--namespace" not in executed[-1]


def test_an_unknown_action_lists_the_available_ones(tmp_path, monkeypatch, capsys):
    plan_path, job_path = _observed_job(tmp_path, monkeypatch, capsys)

    exit_code = main(
        [
            "remediate",
            "--job",
            str(job_path),
            "--plan",
            plan_path,
            "--action",
            "out_of_memory-<hash>-increase_memory_limit",
            "--approver",
            "cavin.otieno",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "unknown remediation action" in captured.err
    assert "out_of_memory-" in captured.err
    assert "Traceback" not in captured.err


def test_a_remediation_without_an_action_lists_the_available_ones(
    tmp_path, monkeypatch, capsys
):
    plan_path, job_path = _observed_job(tmp_path, monkeypatch, capsys)

    exit_code = main(
        [
            "remediate",
            "--job",
            str(job_path),
            "--plan",
            plan_path,
            "--approver",
            "cavin.otieno",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "the available actions are" in captured.err
    assert "out_of_memory-" in captured.err
    assert "Traceback" not in captured.err


def test_a_job_without_actions_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("DEPLOY_AGENT_DRY_RUN", raising=False)
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    job_path = tmp_path / "job.json"
    main(["local-deploy", "--plan", plan_path, "--output", str(job_path)])
    capsys.readouterr()

    exit_code = main(
        [
            "remediate",
            "--job",
            str(job_path),
            "--plan",
            plan_path,
            "--action",
            "increase_memory_limit",
            "--approver",
            "cavin.otieno",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "no remediation actions" in captured.err
    assert "Traceback" not in captured.err
