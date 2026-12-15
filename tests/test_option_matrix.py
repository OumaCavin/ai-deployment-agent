"""Tests for the matrix of the deployment options.

A deployment is a path (local, cloud, machine), a source (a repository, a
folder on this machine, a deployment the agent already made) and a set of
inputs. The options are independent, so every combination has to work and
a plan of one path is never deployed by the command of another path.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from deploy_agent.cli import main
from deploy_agent.config import RepositorySettings, Settings
from deploy_agent.errors import ConfigurationError
from deploy_agent.models import DeploymentRequest, RepositoryRef
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog

from portal_harness import run_portal

PATHS = ["cloud", "local", "vm"]
SOURCES = ["repository", "folder", "previous"]


def _app(tmp_path):
    """An application on this machine."""
    app = tmp_path / "app"
    app.mkdir()
    (app / "package.json").write_text(
        json.dumps({"name": "hello-world", "scripts": {"start": "node server.js"}}),
        encoding="utf-8",
    )
    (app / "server.js").write_text("console.log('hello');\n", encoding="utf-8")
    return app


def _request(app) -> DeploymentRequest:
    """The request of a deployment of an application on this machine."""
    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(app), branch="main"),
        service_name="hello-world",
        namespace="apps",
        image_repository="helloworld",
        live_url_host="app.example.com",
    )


def _plan(tmp_path, target: str) -> str:
    """Build a plan of a path and return the file that holds it."""
    app = _app(tmp_path)
    plan_path = tmp_path / f"{target}.json"
    main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--target",
            target,
            "--service",
            "hello-world",
            "--output",
            str(plan_path),
        ]
    )
    return str(plan_path)


def _run(tmp_path, body):
    """Run the portal script with a document that answers it."""
    try:
        return run_portal(tmp_path, body)
    except RuntimeError:
        pytest.skip("node is not installed")


def test_the_form_carries_the_coordinates_of_its_own_path_and_source(tmp_path):
    """Every combination of a path and a source builds its own request."""
    output = _run(
        tmp_path,
        """
        globalThis.responses["/api/plans"] = {
          body: {
            id: "plan1",
            request: { target: "local", service_name: "tour", namespace: "apps" },
            stack: {},
            findings: [],
          },
        };
        globalThis.responses["/api/plans/plan1/secret"] = {
          body: { required: [], absent: [] },
        };
        globalThis.responses["/api/plans/plan1/suggestion"] = {
          body: { suggestions: [] },
        };
        const form = globalThis.elements["plan-form"];
        const report = {};
        for (const path of ["cloud", "local", "vm"]) {
          for (const source of ["repository", "folder", "previous"]) {
            form.elements.target.value = path;
            form.elements.repo.value = "https://github.com/team/app";
            form.elements.folder.value = "/workspace/app";
            form.elements.service.value = "tour";
            form.elements.namespace.value = "apps";
            portal.state.source = source;
            portal.state.provider = "";
            globalThis.calls.length = 0;
            await form.listeners.submit[0]({ preventDefault: function () {} });
            const sent = globalThis.calls.filter(function (call) {
              return call.url === "/api/plans";
            });
            report[path + "/" + source] = sent.length ? sent[sent.length - 1].body : {};
          }
        }
        console.log(JSON.stringify(report));
        """
    )

    report = json.loads(output)
    for path in PATHS:
        for source in SOURCES:
            body = report[path + "/" + source]
            assert body["target"] == path
            assert body["service_name"] == "tour"
            if source == "folder":
                assert body["repository"]["provider"] == "local"
                assert body["repository"]["url"] == "/workspace/app"
            else:
                assert body["repository"]["provider"] == "auto"
                assert body["repository"]["url"] == "https://github.com/team/app"
            if path == "vm":
                # A machine holds no kubeconfig and no pipeline.
                assert "kubeconfig" not in body
                assert "service_connections" not in body
            else:
                assert "kubeconfig" in body
                assert "workspace_path" in body
            if path == "cloud":
                assert body["service_connections"]["cluster"] == ""
            else:
                assert "service_connections" not in body


@pytest.mark.parametrize("target", PATHS)
def test_the_api_builds_a_plan_for_every_path(target, tmp_path):
    """Every path has a plan of its own."""
    app = _app(tmp_path)
    client = TestClient(create_app())

    response = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(app), "branch": "main"},
            "service_name": "hello-world",
            "namespace": "apps",
            "target": target,
        },
    )

    assert response.status_code == 200
    assert response.json()["request"]["target"] == target


@pytest.mark.parametrize("target", PATHS)
def test_a_plan_of_one_path_is_refused_by_the_commands_of_the_others(target, tmp_path, capsys):
    """A plan never reaches a cluster it was not built for."""
    plan_path = _plan(tmp_path, target)
    commands = {
        "cloud": ["execute", "--plan", plan_path, "--approver", "cavin"],
        "local": ["local-deploy", "--plan", plan_path],
        "vm": ["vm-deploy", "--plan", plan_path, "--approver", "cavin"],
    }

    for other, arguments in commands.items():
        if other == target:
            continue
        exit_code = main(arguments)
        error = capsys.readouterr().err
        assert exit_code == 2
        assert f"the plan was built for the {target} path" in error


@pytest.mark.parametrize(
    "target, local_enabled, remote_enabled, allowed",
    [
        ("local", True, False, True),
        ("local", False, True, False),
        ("remote", True, False, False),
        ("remote", True, True, True),
        ("both", True, True, True),
        ("both", True, False, False),
        ("both", False, True, False),
        ("both", False, False, False),
    ],
)
def test_the_configuration_refuses_a_target_the_modes_forbid(
    target, local_enabled, remote_enabled, allowed
):
    """A target nobody can act on is a configuration error."""
    env = {
        "DEPLOY_AGENT_REPOSITORY_CHANGE_TARGET": target,
        "DEPLOY_AGENT_REPOSITORY_LOCAL_ENABLED": "true" if local_enabled else "false",
        "DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED": "true" if remote_enabled else "false",
    }

    if allowed:
        settings = Settings.from_env(env)
        assert settings.repository.change_target == target
    else:
        with pytest.raises(ConfigurationError):
            Settings.from_env(env)


def test_a_plan_that_names_a_forbidden_target_lands_nowhere(tmp_path):
    """The plan may name a target, and the modes still decide."""
    app = _app(tmp_path)
    settings = Settings.from_env(
        {
            "DEPLOY_AGENT_REPOSITORY_CHANGE_TARGET": "remote",
            "DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED": "true",
            "DEPLOY_AGENT_REPOSITORY_LOCAL_ENABLED": "false",
        }
    )
    agent = DeploymentAgent(settings, audit=AuditLog(path=tmp_path / "audit.log"))
    plan = agent.plan(_request(app))
    plan.request.repository_change_target = "remote"

    with pytest.raises(ConfigurationError) as error:
        agent.apply_repository_step(plan, "not-a-step", "cavin")

    assert "the change would land nowhere" in error.value.message
    assert "DEPLOY_AGENT_REPOSITORY_LOCAL_ENABLED" in (error.value.hint or "")


def test_a_publication_to_a_disabled_remote_is_refused(tmp_path):
    """A branch of the remote repository that is switched off stays empty."""
    app = _app(tmp_path)
    settings = Settings.from_env(
        {
            "DEPLOY_AGENT_REPOSITORY_CHANGE_TARGET": "local",
            "DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED": "false",
        }
    )
    agent = DeploymentAgent(settings, audit=AuditLog(path=tmp_path / "audit.log"))
    plan = agent.plan(_request(app))
    plan.request.repository_change_target = "remote"

    with pytest.raises(ConfigurationError) as error:
        agent.publish_repository_change(plan, "cavin")

    assert "the change would land nowhere" in error.value.message
    assert "DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED" in (error.value.hint or "")


@pytest.mark.parametrize("target", PATHS)
def test_the_environment_of_a_deployment_travels_into_the_plan(target, tmp_path):
    """The environment is an input of the deployment, so it is carried."""
    app = _app(tmp_path)
    agent = DeploymentAgent(Settings(), audit=AuditLog(path=tmp_path / "audit.log"))
    request = _request(app)
    request.target = target
    request.target_environment = "staging"

    plan = agent.plan(request)

    assert plan.request.target_environment == "staging"
    assert plan.request.target == target
    if target == "cloud":
        assert "staging" in plan.artifacts.as_file_map()["azure-pipelines.yaml"]


def test_the_portal_refuses_a_plan_of_the_machine_path(tmp_path):
    """The portal names the command that deploys a plan of a machine."""
    app = _app(tmp_path)
    client = TestClient(create_app())

    plan = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(app), "branch": "main"},
            "service_name": "hello-world",
            "namespace": "apps",
            "target": "vm",
        },
    ).json()

    response = client.post("/api/jobs", json={"approver": "cavin", "plan_id": plan["id"]})

    assert response.status_code == 400
    assert "deploy-agent vm-deploy" in response.json()["detail"]
