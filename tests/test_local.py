"""Tests for the local cluster deployment path."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from deploy_agent.cli import main
from deploy_agent.local import local_steps, port_forward_command, run_steps


def _steps(tmp_path: Path) -> list:
    return local_steps(
        image="helloworld:20260101-abcdef",
        source_root=tmp_path / "source",
        dockerfile=tmp_path / "source" / "Dockerfile.agent",
        manifests=tmp_path / "work" / "k8s",
        namespace="apps",
        service="hello-world",
        cluster="kind-deploy-agent",
    )


def test_local_steps_describe_the_whole_loop(tmp_path):
    steps = _steps(tmp_path)

    purposes = [step.purpose for step in steps]
    assert purposes == [
        "build the image",
        "load the image into the cluster",
        "create the namespace",
        "apply the manifests",
        "read back the memory limit",
        "wait for the rollout",
    ]
    assert steps[0].command[0] == "docker"
    assert steps[0].command[1] == "build"
    assert "helloworld:20260101-abcdef" in steps[0].command
    assert steps[1].command[:3] == ("kind", "load", "docker-image")
    assert steps[1].command[-2:] == ("--name", "kind-deploy-agent")
    assert steps[3].command[-1].endswith("k8s")
    assert steps[5].command[:3] == ("kubectl", "rollout", "status")


def test_the_context_is_passed_to_every_kubectl_call(tmp_path):
    steps = local_steps(
        image="helloworld:tag",
        source_root=tmp_path,
        dockerfile=tmp_path / "Dockerfile",
        manifests=tmp_path / "k8s",
        namespace="apps",
        service="hello-world",
        cluster="kind-deploy-agent",
        context="kind-deploy-agent",
    )

    for step in steps[3:]:
        assert step.command[:3] == ("kubectl", "--context", "kind-deploy-agent")


def test_run_steps_reports_a_failing_step():
    calls = []

    def runner(command, **kwargs):
        calls.append(command)
        if command[0] == "docker":
            return subprocess.CompletedProcess(command, 1, "", "build failed")
        return subprocess.CompletedProcess(command, 0, "ok", "")

    steps = [
        local_steps(
            image="image:tag",
            source_root=Path("/tmp"),
            dockerfile=Path("/tmp/Dockerfile"),
            manifests=Path("/tmp/k8s"),
            namespace="apps",
            service="hello-world",
            cluster="kind-deploy-agent",
        )[0]
    ]

    transcript, failures = run_steps(steps, runner=runner)

    assert len(calls) == 1
    assert transcript[0]["returncode"] == 1
    assert failures and "build the image" in failures[0]
    assert "build failed" in failures[0]


def test_run_steps_ignores_a_failure_when_the_step_allows_it():
    def runner(command, **kwargs):
        return subprocess.CompletedProcess(
            command, 1, "", "the connection to the server was refused"
        )

    steps = [
        local_steps(
            image="image:tag",
            source_root=Path("/tmp"),
            dockerfile=Path("/tmp/Dockerfile"),
            manifests=Path("/tmp/k8s"),
            namespace="apps",
            service="hello-world",
            cluster="kind-deploy-agent",
        )[2]
    ]

    transcript, failures = run_steps(steps, runner=runner)

    assert failures == []
    assert transcript[0]["returncode"] == 1


def test_the_setup_script_prints_the_next_steps():
    """The operator reads what to do next in the script, not in the docs."""
    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "setup_local_registry.sh"
    ).read_text(encoding="utf-8")

    for command in (
        "deploy-agent plan",
        "deploy-agent local-deploy",
        "deploy-agent observe",
        "deploy-agent verify",
        "deploy-agent guidance",
        "deploy-agent public-url",
        "deploy-agent serve",
        "deploy-agent doctor",
    ):
        assert command in script


def test_run_steps_reports_a_missing_binary():
    def runner(command, **kwargs):
        raise FileNotFoundError("docker")

    steps = _steps(Path("/tmp"))

    transcript, failures = run_steps(steps, runner=runner)

    assert len(transcript) == 1
    assert failures and "FileNotFoundError" in failures[0]


def test_port_forward_command_names_the_service():
    command = port_forward_command(service="hello-world", namespace="apps", port=9090)

    assert command == "kubectl port-forward service/hello-world -n apps 9090:80"


def _sample_app(tmp_path: Path) -> Path:
    app = tmp_path / "app"
    app.mkdir()
    (app / "package.json").write_text(
        json.dumps(
            {
                "name": "hello-world",
                "version": "1.0.0",
                "scripts": {"start": "node server.js"},
                "dependencies": {"express": "^4.18.0"},
            }
        ),
        encoding="utf-8",
    )
    (app / "server.js").write_text("console.log('hello');\n", encoding="utf-8")
    return app


def test_the_cli_prints_the_steps_of_a_dry_run(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    app = _sample_app(tmp_path)
    plan_path = tmp_path / "plan.json"

    assert (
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
        == 0
    )
    capsys.readouterr()

    exit_code = main(
        ["local-deploy", "--plan", str(plan_path), "--dry-run", "--cluster", "kind-demo"]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "docker build" in output
    assert "kind load docker-image" in output
    assert "kubectl apply -f" in output
    assert "Dry run, nothing was executed." in output
    assert "kind-demo" in output


def test_the_local_deployment_writes_the_generated_container_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    app = _sample_app(tmp_path)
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

    main(["local-deploy", "--plan", str(plan_path), "--dry-run"])

    generated = (app / "Dockerfile.agent").read_text(encoding="utf-8")
    assert "FROM node:20-alpine AS build" in generated
    assert "npm install" in generated
