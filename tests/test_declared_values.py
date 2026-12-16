"""Tests for the values an application reads, whatever the stack.

The mechanism is not bound to one repository and not bound to one
language: the detector reads the environment of every stack the agent
deploys, and a value the detector cannot see is a value the operator
names, so the workload reads it too.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from deploy_agent.config import Settings
from deploy_agent.models import DeploymentRequest, RepositoryRef
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog


class FakeCluster:
    """A cluster that accepts a secret and holds no key."""

    def __init__(self, settings=None) -> None:
        self.executed: list[list[str]] = []

    def secret_keys(self, namespace, name):
        return []

    def secret_sync_times(self, namespace, selector=None):
        # The driver says nothing, so the agent has no time to report.
        return []

    def run_admin(self, args, namespace=None):
        self.executed.append(list(args))
        return "ok"


def _write(root, files: dict[str, str]):
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _plan_for(tmp_path, name, files):
    """Build a plan of a repository that carries the given files."""
    root = tmp_path / name
    root.mkdir()
    _write(root, files)
    agent = DeploymentAgent(
        Settings.from_env({}), audit=AuditLog(path=tmp_path / "audit.log")
    )
    request = DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(root), branch="main"),
        service_name=name,
        namespace="apps",
        target="local",
    )
    plan = agent.plan(request)
    agent.register_plan(plan)
    return agent, plan


GO_APP = {
    "go.mod": "module example.com/tour\n\ngo 1.22\n",
    "main.go": (
        "package main\n"
        "\n"
        'import (\n\t"fmt"\n\t"os"\n)\n'
        "\n"
        "func main() {\n"
        '\tdatabase := os.Getenv("DATABASE_URL")\n'
        '\tsecret := os.Getenv("STRIPE_SECRET_KEY")\n'
        "\tfmt.Println(database, secret)\n"
        "}\n"
    ),
}

JAVA_APP = {
    "pom.xml": (
        "<project><modelVersion>4.0.0</modelVersion>"
        "<groupId>com.example</groupId><artifactId>tour</artifactId>"
        "<version>1.0</version></project>\n"
    ),
    "src/main/java/App.java": (
        "public class App {\n"
        "  public static void main(String[] args) {\n"
        '    String key = System.getenv("STRIPE_SECRET_KEY");\n'
        '    String url = System.getenv("SUPABASE_URL");\n'
        "    System.out.println(key + url);\n"
        "  }\n"
        "}\n"
    ),
}

DOTNET_APP = {
    "Tour.csproj": (
        "<Project Sdk=\"Microsoft.NET.Sdk\">"
        "<PropertyGroup><TargetFramework>net9.0</TargetFramework>"
        "</PropertyGroup></Project>\n"
    ),
    "Program.cs": (
        "var url = Environment.GetEnvironmentVariable(\"SUPABASE_URL\");\n"
        "var key = Environment.GetEnvironmentVariable(\"STRIPE_SECRET_KEY\");\n"
        "Console.WriteLine(url + key);\n"
    ),
}

PYTHON_APP = {
    "requirements.txt": "fastapi==0.115.0\n",
    "main.py": (
        "import os\n"
        "\n"
        'DATABASE_URL = os.getenv("DATABASE_URL")\n'
        'JWT_SECRET = os.environ["JWT_SECRET"]\n'
        "\n"
        "app = 1\n"
    ),
}

NODE_APP = {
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
        "const url = process.env.SUPABASE_URL;\n"
        "const app = express();\n"
        "app.listen(process.env.PORT || 3000);\n"
    ),
}


@pytest.mark.parametrize(
    "name,files,expected",
    [
        ("tour-go", GO_APP, {"DATABASE_URL", "STRIPE_SECRET_KEY"}),
        ("tour-java", JAVA_APP, {"STRIPE_SECRET_KEY", "SUPABASE_URL"}),
        ("tour-dotnet", DOTNET_APP, {"SUPABASE_URL", "STRIPE_SECRET_KEY"}),
        ("tour-python", PYTHON_APP, {"DATABASE_URL", "JWT_SECRET"}),
        ("tour-node", NODE_APP, {"SUPABASE_URL"}),
    ],
)
def test_the_detector_reads_the_environment_of_every_stack(tmp_path, name, files, expected):
    """A value the application reads belongs in a secret, whatever the language."""
    _agent, plan = _plan_for(tmp_path, name, files)

    assert set(plan.stack.startup_values) == expected


def test_the_workload_of_a_go_application_reads_the_values(tmp_path):
    """The manifest names the values of the application, not of the tour."""
    _agent, plan = _plan_for(tmp_path, "tour-go", GO_APP)

    manifest = plan.artifacts.manifests["k8s/deployment.yaml"]

    assert "DATABASE_URL" in manifest
    assert "STRIPE_SECRET_KEY" in manifest
    assert "tour-go-values" in manifest


def test_a_value_the_operator_declares_reaches_the_workload(tmp_path, monkeypatch):
    """A value the detector cannot see is still a value the application reads."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    agent, plan = _plan_for(tmp_path, "tour-go", GO_APP)

    result = agent.apply_secret(
        plan,
        {
            "DATABASE_URL": "postgres://localhost/tour",
            "SENTRY_DSN": "https://key@sentry.example.com/1",
        },
        "cavin.otieno",
    )

    assert result["declared"] == ["SENTRY_DSN"]
    assert "SENTRY_DSN" in plan.stack.startup_values
    assert "SENTRY_DSN" in plan.request.declared_values
    manifest = plan.artifacts.manifests["k8s/deployment.yaml"]
    assert "SENTRY_DSN" in manifest
    # The secret holds the declared value as well.
    assert "SENTRY_DSN" in result["keys"]
    assert "SENTRY_DSN" not in result["absent"]


def test_the_declaration_is_an_input_of_the_plan(tmp_path):
    """The same repository and the same inputs generate the same artifacts."""
    agent, plan = _plan_for(tmp_path, "tour-go", GO_APP)
    plan.request = plan.request.model_copy(
        update={"declared_values": ["SENTRY_DSN"]}
    )
    plan.stack = plan.stack.model_copy(
        update={
            "startup_values": sorted(
                set(plan.stack.startup_values) | {"SENTRY_DSN"}
            )
        }
    )
    agent.register_plan(plan)

    again = agent.plan(plan.request)

    assert "SENTRY_DSN" in again.stack.startup_values
    assert "the operator declared the values: SENTRY_DSN" in again.stack.evidence


def test_the_portal_creates_the_secret_of_any_repository(tmp_path, monkeypatch):
    """The panel asks for the values of the plan, not of a fixed list."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    root = tmp_path / "tour-go"
    root.mkdir()
    _write(root, GO_APP)
    app = create_app()
    client = TestClient(app)

    plan = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(root), "branch": "main"},
            "service_name": "tour-go",
            "namespace": "apps",
            "target": "local",
        },
    )
    assert plan.status_code == 200
    plan_id = plan.json()["id"]

    secret = client.get(f"/api/plans/{plan_id}/secret")
    assert secret.status_code == 200
    assert set(secret.json()["required"]) == {"DATABASE_URL", "STRIPE_SECRET_KEY"}

    answer = client.post(
        f"/api/plans/{plan_id}/secret",
        json={
            "values": {
                "DATABASE_URL": "postgres://localhost/tour",
                "SENTRY_DSN": "https://key@sentry.example.com/1",
            },
            "approver": "cavin.otieno",
        },
    )

    assert answer.status_code == 200
    body = answer.json()
    assert body["secret"] == "tour-go-values"
    assert body["declared"] == ["SENTRY_DSN"]
    assert "SENTRY_DSN" in body["keys"]
    assert "postgres://localhost/tour" not in json.dumps(body)

def test_a_helper_of_another_language_does_not_lend_its_values(tmp_path):
    """The values of the application are the values of its own stack."""
    files = dict(NODE_APP)
    files["tools/helper.py"] = (
        "import os\n"
        "\n"
        'HELPER_TOKEN = os.getenv("HELPER_TOKEN")\n'
    )
    _agent, plan = _plan_for(tmp_path, "tour-with-helper", files)

    assert plan.stack.startup_values == ["SUPABASE_URL"]
    assert "HELPER_TOKEN" not in plan.artifacts.manifests["k8s/deployment.yaml"]
