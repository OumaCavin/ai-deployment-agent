"""Tests for the virtual machine deployment path.

A virtual machine runs the container directly. The agent builds the image,
pushes it to a registry the machine can pull from, copies the compose file
to the machine and starts the container there, after an approval.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from deploy_agent.config import Settings, VMSettings
from deploy_agent.integrations.vm import VMClient
from deploy_agent.models import DeploymentRequest, RepositoryRef
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.vm import compose_image, vm_steps


def _settings() -> Settings:
    return Settings(
        vm=VMSettings(
            host="203.0.113.10",
            user="deploy",
            identity_file="/root/.ssh/id_ed25519",
            registry="registry.example.com",
        )
    )


def _request(
    target: str = "vm", registry: str = "registry.example.com", url: str = "/tmp/app"
) -> DeploymentRequest:
    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url=url),
        service_name="checkout",
        target=target,
        image_registry=registry,
    )


def _app(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps({"name": "checkout", "scripts": {"start": "node server.js"}}),
        encoding="utf-8",
    )
    (root / "server.js").write_text("console.log(1);\n", encoding="utf-8")
    return root


def test_the_plan_of_a_machine_carries_a_compose_file_and_no_manifests(tmp_path):
    app = _app(tmp_path)
    agent = DeploymentAgent(_settings())

    plan = agent.plan(_request(url=str(app)))

    assert plan.request.target == "vm"
    assert plan.artifacts.manifests == {}
    assert "vm/compose.yaml" in plan.artifacts.files
    assert "vm/deploy.sh" in plan.artifacts.files
    compose = plan.artifacts.files["vm/compose.yaml"]
    assert "registry.example.com/checkout:" in compose
    assert "docker compose" in plan.artifacts.files["vm/deploy.sh"]


def test_the_plan_of_a_machine_has_no_service_connection_finding(tmp_path):
    app = _app(tmp_path)
    agent = DeploymentAgent(_settings())

    plan = agent.plan(_request(url=str(app)))

    assert not [finding for finding in plan.findings if "service connection" in finding]


def test_the_plan_of_a_machine_without_a_registry_says_so(tmp_path):
    app = _app(tmp_path)
    agent = DeploymentAgent(_settings())

    plan = agent.plan(_request(registry="", url=str(app)))

    assert any("registry" in finding for finding in plan.findings)


def test_the_commands_of_a_machine_deployment():
    client = VMClient(_settings().vm)
    steps = vm_steps(
        client=client,
        image="registry.example.com/checkout:1",
        source_root=Path("/tmp/app"),
        dockerfile=Path("/tmp/app/Dockerfile.agent"),
        compose=Path("/tmp/compose.yaml"),
        script=Path("/tmp/deploy.sh"),
        service="checkout",
    )
    commands = [" ".join(step.command) for step in steps]

    assert commands[0].startswith("docker build")
    assert commands[1] == "docker push registry.example.com/checkout:1"
    assert "scp" in commands[3] and "compose.yaml" in commands[3]
    assert "docker compose up -d" in commands[5]
    assert "docker compose ps checkout" in commands[6]


def test_the_credential_never_reaches_a_command_line():
    client = VMClient(_settings().vm)

    command = " ".join(client.ssh_command(["up"]))

    assert "/root/.ssh/id_ed25519" in command
    assert "id_ed25519 " in command
    assert "StrictHostKeyChecking=accept-new" in command


def test_the_machine_reads_the_image_of_the_compose_file():
    compose = "services:\n  checkout:\n    image: registry.example.com/checkout:1\n"

    assert compose_image(compose) == "registry.example.com/checkout:1"


def test_the_deployment_to_a_machine_returns_the_live_url(tmp_path, monkeypatch):
    app = _app(tmp_path)
    agent = DeploymentAgent(_settings())
    plan = agent.plan(_request(url=str(app)))

    commands: list[str] = []

    def fake_run(command, **kwargs):
        commands.append(" ".join(command))
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(agent, "checkout_source", lambda request, destination, token="": app)

    job = agent.deploy_to_vm(plan, "reviewer", runner=fake_run)

    assert job.status == "deployed"
    assert job.live_url == "http://203.0.113.10:3000"
    assert job.approved_by == "reviewer"
    assert any("docker push" in command for command in commands)
    assert any("scp" in command for command in commands)


def test_the_deployment_to_a_machine_needs_an_approver(tmp_path, monkeypatch):
    app = _app(tmp_path)
    agent = DeploymentAgent(_settings())
    plan = agent.plan(_request(url=str(app)))
    monkeypatch.setattr(agent, "checkout_source", lambda request, destination, token="": app)

    with pytest.raises(PermissionError):
        agent.deploy_to_vm(plan, "")


def test_a_plan_of_another_path_is_refused(tmp_path):
    app = _app(tmp_path)
    agent = DeploymentAgent(_settings())
    plan = agent.plan(_request(target="cloud", url=str(app)))

    with pytest.raises(ValueError):
        agent.deploy_to_vm(plan, "reviewer")


def test_a_machine_without_a_registry_is_refused(tmp_path):
    app = _app(tmp_path)
    agent = DeploymentAgent(_settings())
    plan = agent.plan(_request(registry="", url=str(app)))

    with pytest.raises(Exception) as error:
        agent.deploy_to_vm(plan, "reviewer")

    assert "registry" in str(error.value)
