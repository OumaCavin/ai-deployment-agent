"""Tests for the port and the tool of the start command.

The start command of a project names the port the application serves
and the tool it runs. The port is the one the readiness probe has to
check, and a tool that belongs to the project has to be in the image,
or the container starts without it.
"""

from __future__ import annotations

import json

from deploy_agent.detection import (
    detect_port_from_command,
    detect_tool_from_command,
    resolve_script,
)

from conftest import FakeKubernetes


def _project(folder, start, dev_dependencies=None):
    """Write a node project with the given start script."""
    folder.mkdir(parents=True, exist_ok=True)
    package = {
        "name": "eduvibe-app",
        "version": "2.0.0",
        "scripts": {"start": start},
        "engines": {"node": ">=18.0.0"},
    }
    if dev_dependencies is not None:
        package["devDependencies"] = dev_dependencies
    (folder / "package.json").write_text(json.dumps(package, indent=2), encoding="utf-8")
    (folder / "index.html").write_text("<html></html>", encoding="utf-8")
    return folder


def _plan(settings, tmp_path, folder, name="eduvibe-app"):
    from deploy_agent.models import DeploymentRequest, RepositoryRef
    from deploy_agent.orchestrator import DeploymentAgent
    from deploy_agent.security import AuditLog

    agent = DeploymentAgent(
        settings,
        kube=FakeKubernetes(),
        audit=AuditLog(path=tmp_path / "audit.log"),
    )
    return agent.plan(
        DeploymentRequest(
            repository=RepositoryRef(provider="local", url=str(folder), branch="main"),
            service_name=name,
            namespace="apps",
        )
    )


def test_the_port_of_the_start_command_is_the_port_the_probe_checks(settings, tmp_path):
    """The application serves the port its start command names."""
    folder = _project(tmp_path / "site", "npx serve . -l 8080")

    plan = _plan(settings, tmp_path, folder)

    assert plan.stack.port == 8080
    assert plan.stack.port_source == "the start command"
    manifest = plan.artifacts.manifests["k8s/deployment.yaml"]
    assert "containerPort: 8080" in manifest
    assert "port: 8080" in manifest
    assert "EXPOSE 8080" in plan.artifacts.dockerfile


def test_the_plan_says_where_the_port_came_from(settings, tmp_path):
    """A reader sees the port of the start command next to the plan."""
    folder = _project(tmp_path / "site", "npx serve . -l 8080")

    plan = _plan(settings, tmp_path, folder)

    assert any(
        "start command listens on port 8080" in finding for finding in plan.findings
    )


def test_a_tool_of_the_project_stays_in_the_image(settings, tmp_path):
    """The prune would take the tool away, so the image keeps it."""
    folder = _project(
        tmp_path / "site",
        "npx serve . -l 8080",
        dev_dependencies={"serve": "^14.2.1"},
    )

    plan = _plan(settings, tmp_path, folder)

    assert plan.stack.runtime_needs_dev_dependencies is True
    assert "npm prune" not in plan.artifacts.dockerfile
    assert any(
        "development dependencies stay in the image" in finding
        for finding in plan.findings
    )


def test_a_project_without_a_tool_keeps_the_prune(settings, tmp_path):
    """A project that needs no tool of its own keeps the small image."""
    folder = _project(
        tmp_path / "site",
        "node server.js",
        dev_dependencies={"serve": "^14.2.1"},
    )

    plan = _plan(settings, tmp_path, folder)

    assert plan.stack.runtime_needs_dev_dependencies is False
    assert "npm prune" in plan.artifacts.dockerfile


def test_a_start_command_without_a_port_keeps_the_port_of_the_source(settings, tmp_path):
    """The command that names no port leaves the port of the source alone."""
    folder = _project(tmp_path / "site", "node server.js")
    (folder / "server.js").write_text(
        "const port = process.env.PORT || 4000;\n", encoding="utf-8"
    )

    plan = _plan(settings, tmp_path, folder)

    assert plan.stack.port == 4000
    assert plan.stack.port_source == "the source"


def test_the_port_of_a_command_is_read_from_the_flags_it_carries():
    """The flags of the common servers name the port they serve."""
    assert detect_port_from_command("npx serve . -l 8080") == 8080
    assert detect_port_from_command("npx live-server . -p 3000") == 3000
    assert detect_port_from_command("next start -p 4000") == 4000
    assert detect_port_from_command("node server.js --port 5000") == 5000
    assert detect_port_from_command("python -m http.server 9000") == 9000
    assert detect_port_from_command("PORT=7000 npm start") == 7000
    assert detect_port_from_command("npm start") is None
    assert detect_port_from_command("serve -l $PORT") is None


def test_the_script_of_a_command_is_resolved():
    """The command that runs is the script of the project."""
    package = {"scripts": {"start": "npx serve . -l 8080", "build": "node build.js"}}

    assert resolve_script(package, "npm start") == "npx serve . -l 8080"
    assert resolve_script(package, "npm run build") == "node build.js"
    assert resolve_script(package, "node server.js") == "node server.js"
    assert resolve_script({}, "npm start") == "npm start"


def test_the_tool_of_a_command_is_the_one_it_runs_with_npx():
    """The tool of a command is named after the npx of the command."""
    assert detect_tool_from_command("npx serve . -l 8080") == "serve"
    assert detect_tool_from_command("npx --yes live-server . -p 3000") == "live-server"
    assert detect_tool_from_command("node server.js") == ""
