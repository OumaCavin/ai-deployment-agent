"""Tests for a step that changes the source of an application.

The command runs in a checkout of the source and never in a cluster:
the cluster runs the image, and the image is built from the source.
Where the change lands is a setting of the operator.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from deploy_agent.cli import main
from deploy_agent.config import Settings
from deploy_agent.errors import ConfigurationError
from deploy_agent.models import DeploymentRequest, RepositoryRef
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog

APP = {
    "package.json": json.dumps(
        {
            "name": "tour",
            "version": "1.0.0",
            "scripts": {"start": "node server.js"},
            "dependencies": {"express": "^4.18.0"},
        }
    ),
    "server.js": (
        "const express = require('express');\n"
        "const helmet = require('helmet');\n"
        "const app = express();\n"
        "app.listen(process.env.PORT || 3000);\n"
    ),
}

IDENTITY = [
    "-c",
    "user.email=agent@deploy-agent",
    "-c",
    "user.name=deploy-agent",
]


def _app(tmp_path, name: str = "tour"):
    """A folder with the source of a Node application."""
    root = tmp_path / name
    root.mkdir(exist_ok=True)
    for filename, content in APP.items():
        (root / filename).write_text(content, encoding="utf-8")
    return root


def _repository_with_a_remote(tmp_path):
    """A checkout of a repository that has a remote of its own."""
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "--quiet", str(remote)], check=True)
    source = tmp_path / "checkout"
    subprocess.run(
        ["git", "clone", "--quiet", str(remote), str(source)], check=True
    )
    for filename, content in APP.items():
        (source / filename).write_text(content, encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(source), *IDENTITY, "add", "--all"], check=True
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(source),
            *IDENTITY,
            "commit",
            "--quiet",
            "--message",
            "the first version",
        ],
        check=True,
    )
    return source, remote


def _agent(tmp_path, env=None):
    """An agent whose working copy is kept in the folder of the test."""
    values = {"DEPLOY_AGENT_WORK_DIR": str(tmp_path / "work")}
    values.update(env or {})
    settings = Settings.from_env(values)
    return DeploymentAgent(
        settings, audit=AuditLog(path=tmp_path / "audit.log")
    )


def _plan(agent, root, target: str = ""):
    request = DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(root), branch="main"),
        service_name="tour",
        namespace="apps",
        target="local",
        repository_change_target=target,
    )
    plan = agent.plan(request)
    agent.register_plan(plan)
    return plan


def _fake_npm(monkeypatch):
    """Replace the command of a step with one that only writes the manifest.

    The command of the step is the only thing the test does not run:
    a test suite that installs modules is a test suite that needs a
    network and a package manager.
    """
    real_run = subprocess.run

    def fake_run(command, cwd=None, **kwargs):
        if command and command[0] == "npm":
            target = Path(cwd) / "package.json"
            package = json.loads(target.read_text(encoding="utf-8"))
            package["dependencies"]["helmet"] = "^9.0.0"
            target.write_text(json.dumps(package, indent=2), encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, "added 1 package", "")
        return real_run(command, cwd=cwd, **kwargs)

    monkeypatch.setattr("deploy_agent.orchestrator.subprocess.run", fake_run)


def test_the_target_comes_from_the_configuration(tmp_path):
    """The operator chooses where a change lands."""
    agent = _agent(
        tmp_path,
        {
            "DEPLOY_AGENT_REPOSITORY_CHANGE_TARGET": "remote",
            "DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED": "true",
        },
    )
    plan = _plan(agent, _app(tmp_path))

    assert agent.change_target(plan) == "remote"


def test_the_plan_may_name_the_target(tmp_path):
    """The plan of a deployment may choose its own target."""
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path), target="both")

    assert agent.change_target(plan) == "both"


def test_a_target_that_is_not_enabled_is_refused(tmp_path):
    """A target nobody can act on is a configuration error."""
    with pytest.raises(ConfigurationError):
        Settings.from_env(
            {
                "DEPLOY_AGENT_REPOSITORY_CHANGE_TARGET": "remote",
                "DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED": "false",
            }
        )


def test_both_needs_the_two_modes(tmp_path):
    """The target both needs the working copy and the branch."""
    with pytest.raises(ConfigurationError):
        Settings.from_env(
            {
                "DEPLOY_AGENT_REPOSITORY_CHANGE_TARGET": "both",
                "DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED": "false",
            }
        )


def test_the_approval_of_a_deployment_cannot_be_turned_off():
    """Every deployment waits for the name of the person who accepted it."""
    with pytest.raises(ConfigurationError):
        Settings.from_env({"DEPLOY_AGENT_REPOSITORY_REQUIRE_APPROVAL": "false"})


def test_the_command_is_built_by_the_agent(tmp_path):
    """A step the model named never carries a command of its own."""
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))

    assert agent.repository_command(plan, "declare:helmet") == [
        "npm",
        "install",
        "helmet",
        "--save",
    ]


def test_a_name_that_is_not_a_module_is_refused(tmp_path):
    """The name comes from the source, so it is checked."""
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))

    with pytest.raises(ValueError):
        agent.repository_command(plan, "declare:helmet; rm -rf /")
    with pytest.raises(ValueError):
        agent.repository_command(plan, "restart_rollout")


def test_the_step_needs_the_approver_of_the_change(tmp_path):
    """The approval of a change is not the approval of the deployment."""
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))

    with pytest.raises(PermissionError):
        agent.apply_repository_step(plan, "declare:helmet", "")


def test_the_command_runs_in_the_checkout_of_the_source(monkeypatch, tmp_path):
    """The change lands in a checkout, and the diff says what it is."""
    agent = _agent(tmp_path)
    root = _app(tmp_path)
    plan = _plan(agent, root)
    _fake_npm(monkeypatch)

    result = agent.apply_repository_step(plan, "declare:helmet", "cavin.otieno")

    assert result["command"] == "npm install helmet --save"
    assert result["changed"] is True
    assert "helmet" in result["diff"]
    assert result["target"] == "local"
    # The command runs in the checkout of the agent, not in the tree of
    # the operator and never in a cluster.
    assert result["root"] == str(tmp_path / "work" / plan.id / "source")
    assert "helmet" not in (root / "package.json").read_text(encoding="utf-8")


def test_the_change_is_audited_with_its_own_approver(monkeypatch, tmp_path):
    """The trail names the person who accepted the change."""
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))
    _fake_npm(monkeypatch)

    agent.apply_repository_step(plan, "declare:helmet", "cavin.otieno")

    events = [
        entry
        for entry in agent._audit.entries
        if entry["event"] == "repository.step_applied"
    ]
    assert events
    assert events[0]["approver"] == "cavin.otieno"
    assert events[0]["command"] == "npm install helmet --save"


def test_the_image_is_built_from_the_working_copy(monkeypatch, tmp_path):
    """The change reaches the workload, because the image comes from the copy."""
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path))
    _fake_npm(monkeypatch)
    agent.apply_repository_step(plan, "declare:helmet", "cavin.otieno")

    assert agent._local_source_root(plan) == agent.working_copy_path(plan)


def test_the_publish_needs_a_target_that_has_a_branch(tmp_path):
    """The local target never writes to the remote repository."""
    agent = _agent(tmp_path)
    plan = _plan(agent, _app(tmp_path), target="local")

    with pytest.raises(ConfigurationError):
        agent.publish_repository_change(plan, "cavin.otieno")


def test_a_source_without_a_remote_is_not_published(tmp_path):
    """A folder without a remote has no branch to push."""
    agent = _agent(
        tmp_path, {"DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED": "true"}
    )
    plan = _plan(agent, _app(tmp_path), target="remote")

    with pytest.raises(ConfigurationError):
        agent.publish_repository_change(plan, "cavin.otieno")


def test_the_change_is_pushed_to_a_branch(monkeypatch, tmp_path):
    """The branch waits for the review of the diff, and then it is pushed."""
    agent = _agent(
        tmp_path, {"DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED": "true"}
    )
    source, remote = _repository_with_a_remote(tmp_path)
    plan = _plan(agent, source, target="remote")
    _fake_npm(monkeypatch)
    agent.apply_repository_step(plan, "declare:helmet", "cavin.otieno")

    result = agent.publish_repository_change(plan, "cavin.otieno")

    assert result["pushed"] is True
    assert result["branch"].startswith("agent/")
    branches = subprocess.run(
        ["git", "-C", str(remote), "branch", "--list", result["branch"]],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    assert result["branch"] in branches


def test_the_credential_reaches_the_push_and_not_the_command(monkeypatch, tmp_path):
    """An https remote needs a credential, and it never reaches an argument."""
    agent = _agent(
        tmp_path,
        {
            "DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED": "true",
            "DEPLOY_AGENT_REPOSITORY_REMOTE_PROVIDER": "github",
        },
    )
    source, _remote = _repository_with_a_remote(tmp_path)
    subprocess.run(
        [
            "git",
            "-C",
            str(source),
            "remote",
            "set-url",
            "origin",
            "https://github.com/example/tour.git",
        ],
        check=True,
    )
    plan = _plan(agent, source, target="remote")
    _fake_npm(monkeypatch)
    monkeypatch.setenv("GITHUB_TOKEN", "token-of-the-test")
    agent.apply_repository_step(plan, "declare:helmet", "cavin.otieno")
    pushed: list[dict] = []

    def fake_push(root, branch, remote="origin", username="", token="", runner=None):
        pushed.append({"branch": branch, "token": token, "username": username})
        return subprocess.CompletedProcess(["git", "push"], 0, "done", "")

    monkeypatch.setattr("deploy_agent.integrations.git.push", fake_push)

    result = agent.publish_repository_change(plan, "cavin.otieno")

    assert result["pushed"] is True
    assert pushed and pushed[0]["token"] == "token-of-the-test"


def test_a_change_without_a_diff_is_not_published(tmp_path):
    """A branch that holds nothing is not a change."""
    agent = _agent(
        tmp_path, {"DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED": "true"}
    )
    source, _remote = _repository_with_a_remote(tmp_path)
    plan = _plan(agent, source, target="remote")

    with pytest.raises(ConfigurationError):
        agent.publish_repository_change(plan, "cavin.otieno")


def _plan_file(monkeypatch, tmp_path):
    """Build a plan of the local path and return the file that holds it."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("DEPLOY_AGENT_WORK_DIR", str(tmp_path / "work"))
    plan_path = tmp_path / "plan.json"
    main(
        [
            "plan",
            "--repo",
            str(_app(tmp_path)),
            "--provider",
            "local",
            "--service",
            "tour",
            "--namespace",
            "apps",
            "--target",
            "local",
            "--output",
            str(plan_path),
        ]
    )
    return plan_path


def test_the_dry_run_of_the_step_runs_nothing(monkeypatch, tmp_path, capsys):
    """The command of the step is named before it runs."""
    plan_path = _plan_file(monkeypatch, tmp_path)

    exit_code = main(
        [
            "repository-step",
            "--plan",
            str(plan_path),
            "--step",
            "declare:helmet",
            "--dry-run",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "npm install helmet --save" in output
    assert not (tmp_path / "work").exists()


def test_the_command_of_the_step_needs_the_approver(monkeypatch, tmp_path, capsys):
    """A change without the name of a person is not made."""
    plan_path = _plan_file(monkeypatch, tmp_path)

    exit_code = main(
        [
            "repository-step",
            "--plan",
            str(plan_path),
            "--step",
            "declare:helmet",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "accepted it" in captured.err


def test_the_portal_runs_the_step_of_the_repository(monkeypatch, tmp_path):
    """The click on the step reaches the agent."""
    app = create_app(
        settings=Settings.from_env({"DEPLOY_AGENT_WORK_DIR": str(tmp_path / "work")})
    )
    client = TestClient(app)
    _fake_npm(monkeypatch)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(_app(tmp_path)), "branch": "main"},
            "service_name": "tour",
            "namespace": "apps",
            "target": "local",
        },
    )
    plan_id = response.json()["id"]

    answer = client.post(
        f"/api/plans/{plan_id}/repository-step",
        json={"step_id": "declare:helmet", "approver": "cavin.otieno"},
    )

    assert answer.status_code == 200
    body = answer.json()
    assert body["command"] == "npm install helmet --save"
    assert "helmet" in body["diff"]


def test_the_portal_asks_for_the_approver_of_the_change(monkeypatch, tmp_path):
    """The change waits for the name of the person who accepted it."""
    app = create_app(
        settings=Settings.from_env({"DEPLOY_AGENT_WORK_DIR": str(tmp_path / "work")})
    )
    client = TestClient(app)
    _fake_npm(monkeypatch)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(_app(tmp_path)), "branch": "main"},
            "service_name": "tour",
            "namespace": "apps",
            "target": "local",
        },
    )
    plan_id = response.json()["id"]

    answer = client.post(
        f"/api/plans/{plan_id}/repository-step",
        json={"step_id": "declare:helmet", "approver": "   "},
    )

    assert answer.status_code == 403


def test_the_portal_does_not_publish_to_a_local_target(monkeypatch, tmp_path):
    """The panel refuses to write to the remote when the target is local."""
    app = create_app(
        settings=Settings.from_env({"DEPLOY_AGENT_WORK_DIR": str(tmp_path / "work")})
    )
    client = TestClient(app)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(_app(tmp_path)), "branch": "main"},
            "service_name": "tour",
            "namespace": "apps",
            "target": "local",
            "repository_change_target": "local",
        },
    )
    plan_id = response.json()["id"]

    answer = client.post(
        f"/api/plans/{plan_id}/repository-step/publish",
        json={"approver": "cavin.otieno"},
    )

    assert answer.status_code == 400
    assert "does not publish to a branch" in answer.json()["detail"]


def test_the_portal_names_the_modes_of_the_change(tmp_path):
    """The portal is told what the agent can act on."""
    app = create_app(
        settings=Settings.from_env({"DEPLOY_AGENT_WORK_DIR": str(tmp_path / "work")})
    )
    client = TestClient(app)

    answer = client.get("/api/settings")

    assert answer.status_code == 200
    repository = answer.json()["repository"]
    assert repository["change_target"] == "local"
    assert repository["local_enabled"] is True
    assert repository["remote_enabled"] is False
    assert repository["source_dir"] == "source"


def test_the_portal_names_where_the_change_lands(tmp_path):
    """The panel of the change says where it lands."""
    app = create_app(
        settings=Settings.from_env({"DEPLOY_AGENT_WORK_DIR": str(tmp_path / "work")})
    )
    client = TestClient(app)

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(_app(tmp_path)), "branch": "main"},
            "service_name": "tour",
            "namespace": "apps",
            "target": "local",
            "repository_change_target": "both",
        },
    )
    plan_id = response.json()["id"]

    answer = client.get(f"/api/plans/{plan_id}/repository-change")

    assert answer.status_code == 200
    body = answer.json()
    assert body["target"] == "both"
    assert body["changed"] is False
