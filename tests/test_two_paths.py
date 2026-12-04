"""Tests for the two deployment paths and their independent configuration.

The local path and the cloud path run side by side on the same machine. Each
one carries its own cluster, its own registry and its own connections, so a
local deployment is never influenced by the cloud configuration and the other
way round.
"""

from __future__ import annotations

import argparse
import base64
import json

from deploy_agent.cli import _build_service_connection, main
from deploy_agent.config import CloudSettings, LocalSettings, Settings

from test_local_loop import FakeKubernetes, _successful_steps

KUBECONFIG = """apiVersion: v1
kind: Config
current-context: kind-deploy-agent
clusters:
- name: kind-deploy-agent
  cluster:
    server: https://127.0.0.1:6443
contexts:
- name: kind-deploy-agent
  context:
    cluster: kind-deploy-agent
    user: kind-deploy-agent
users:
- name: kind-deploy-agent
  user: {}
"""


def _app(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "package.json").write_text(
        json.dumps({"name": "hello-world", "scripts": {"start": "node server.js"}}),
        encoding="utf-8",
    )
    (app / "server.js").write_text("console.log('hello');\n", encoding="utf-8")
    return app


def _plan(tmp_path, target: str) -> str:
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


def test_the_two_profiles_are_read_from_their_own_variables():
    settings = Settings.from_env(
        {
            "DEPLOY_AGENT_LOCAL_CLUSTER": "kind-local",
            "DEPLOY_AGENT_LOCAL_NAMESPACE": "apps",
            "DEPLOY_AGENT_LOCAL_REGISTRY": "localhost:5000",
            "DEPLOY_AGENT_LOCAL_CONTEXT": "kind-local",
            "AZURE_DEVOPS_ORG": "my-org",
            "AZURE_DEVOPS_PAT": "secret-token",
            "DEPLOY_AGENT_CLOUD_NAMESPACE": "production",
            "DEPLOY_AGENT_CLOUD_CONTEXT": "aks-production",
        }
    )

    assert settings.local.cluster == "kind-local"
    assert settings.local.namespace == "apps"
    assert settings.local.registry == "localhost:5000"
    assert settings.local.context == "kind-local"
    assert settings.cloud.namespace == "production"
    assert settings.cloud.context == "aks-production"
    assert settings.azure_devops is not None
    assert settings.azure_devops.organization == "my-org"


def test_a_local_profile_knows_nothing_about_the_cloud():
    settings = Settings.from_env(
        {
            "AZURE_DEVOPS_ORG": "my-org",
            "AZURE_DEVOPS_PAT": "secret-token",
            "DEPLOY_AGENT_CLOUD_CONTEXT": "aks-production",
            "DEPLOY_AGENT_CLOUD_KUBECONFIG": "/home/cavin/.kube/aks",
        }
    )

    assert settings.local.context == ""
    assert settings.local.kubeconfig is None
    assert settings.cloud.context == "aks-production"
    assert settings.cloud.kubeconfig == "/home/cavin/.kube/aks"


def test_a_local_plan_carries_the_defaults_of_the_local_path(tmp_path):
    with open(_plan(tmp_path, "local"), encoding="utf-8") as handle:
        plan = json.load(handle)

    assert plan["request"]["target"] == "local"
    assert plan["request"]["namespace"] == "apps"
    assert plan["request"]["image_registry"] == ""
    assert plan["request"]["service_connections"]["registry"] == "local-registry"


def test_a_cloud_plan_carries_the_defaults_of_the_cloud_path(tmp_path):
    with open(_plan(tmp_path, "cloud"), encoding="utf-8") as handle:
        plan = json.load(handle)

    assert plan["request"]["target"] == "cloud"
    assert plan["request"]["namespace"] == "default"
    assert plan["request"]["image_registry"] == ""
    assert plan["request"]["service_connections"]["registry"] == "acr-service-connection"
    assert plan["request"]["service_connections"]["cluster"] == "kubernetes-service-connection"


def test_the_local_path_refuses_a_cloud_plan(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    plan_path = _plan(tmp_path, "cloud")
    capsys.readouterr()

    exit_code = main(["local-deploy", "--plan", plan_path])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "built for the cloud path" in captured.err
    assert "--target local" in captured.err


def test_the_cloud_path_refuses_a_local_plan(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("DEPLOY_AGENT_DRY_RUN", raising=False)
    plan_path = _plan(tmp_path, "local")
    capsys.readouterr()

    exit_code = main(["execute", "--plan", plan_path, "--approver", "cavin.otieno"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "built for the local path" in captured.err
    assert "--target cloud" in captured.err


def test_the_kubernetes_connection_carries_the_cloud_cluster(tmp_path):
    cloud_config = tmp_path / "aks.kubeconfig"
    cloud_config.write_text(KUBECONFIG, encoding="utf-8")
    local_config = tmp_path / "kind.kubeconfig"
    local_config.write_text(KUBECONFIG, encoding="utf-8")

    settings = Settings(
        local=LocalSettings(kubeconfig=str(local_config), context="kind-deploy-agent"),
        cloud=CloudSettings(
            kubeconfig=str(cloud_config),
            context="aks-production",
            namespace="production",
        ),
    )
    args = argparse.Namespace(
        type="kubernetes",
        name="aks",
        url="",
        username="",
        email="",
        password_env="",
        namespace="",
        kubeconfig="",
        context="",
        accept_untrusted_certs=False,
        payload="",
    )

    payload = _build_service_connection(args, settings)

    encoded = payload["authorization"]["parameters"]["kubeconfig"]
    assert base64.b64decode(encoded).decode("utf-8") == KUBECONFIG
    assert payload["data"]["namespace"] == "production"
    assert payload["data"]["context"] == "aks-production"


def test_the_kubernetes_connection_never_falls_back_to_the_local_kubeconfig(tmp_path):
    local_config = tmp_path / "kind.kubeconfig"
    local_config.write_text(KUBECONFIG, encoding="utf-8")
    settings = Settings(local=LocalSettings(kubeconfig=str(local_config)))
    args = argparse.Namespace(
        type="kubernetes",
        name="aks",
        url="",
        username="",
        email="",
        password_env="",
        namespace="",
        kubeconfig="",
        context="",
        accept_untrusted_certs=False,
        payload="",
    )

    try:
        _build_service_connection(args, settings)
    except Exception as error:  # noqa: BLE001 - the type is checked below
        assert "cloud cluster" in str(error)
    else:  # pragma: no cover - the connection must not be built
        raise AssertionError("the local kubeconfig must not reach the cloud connection")


def test_the_local_job_records_the_cluster_it_reached(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, "local")
    job_path = tmp_path / "job.json"
    main(["local-deploy", "--plan", plan_path, "--output", str(job_path)])
    capsys.readouterr()

    job = json.loads(job_path.read_text(encoding="utf-8"))

    assert job["extra"]["mode"] == "local"
    assert job["extra"]["target"] == "local"
    assert job["extra"]["context"] == "kind-deploy-agent"
    assert job["extra"]["cluster"] == "kind-deploy-agent"