"""Tests for the runtime the repository asks for and for the origin of a failure.

The base image has to carry the version the project declares, and the logs
of a failing container name the place in the code that failed. Both are read
from the repository, without a parameter from the developer.
"""

from __future__ import annotations

from deploy_agent.detection import detect_stack
from deploy_agent.diagnosis import extract_code_references
from deploy_agent.generators import render_dockerfile


def test_the_node_image_carries_the_version_the_project_asks_for():
    stack = detect_stack(
        ["package.json"],
        {"package.json": "{\"engines\": {\"node\": \">=22\"}}"},
    )

    assert stack.runtime_version == "22"
    assert stack.base_image == "node:22-alpine"
    assert "FROM node:22-alpine" in render_dockerfile(stack)


def test_a_node_project_that_asks_for_an_old_version_gets_a_maintained_image():
    stack = detect_stack(
        ["package.json"],
        {"package.json": "{\"engines\": {\"node\": \">=6\"}}"},
    )

    assert stack.runtime_version == "20"
    assert stack.base_image == "node:20-alpine"


def test_the_python_image_carries_the_version_the_project_asks_for():
    stack = detect_stack(
        ["pyproject.toml", "app.py"],
        {"pyproject.toml": "[project]\nrequires-python = \">=3.9\"\n"},
    )

    assert stack.runtime_version == "3.9"
    assert stack.base_image == "python:3.9-slim"


def test_the_go_image_carries_the_version_of_the_module():
    stack = detect_stack(["go.mod"], {"go.mod": "module example\n\ngo 1.21\n"})

    assert stack.runtime_version == "1.21"
    assert stack.base_image == "golang:1.21"


def test_the_dotnet_image_carries_the_framework_the_project_targets():
    stack = detect_stack(
        ["Api/Api.csproj"],
        {"Api/Api.csproj": "<Project Sdk=\"Microsoft.NET.Sdk\"><PropertyGroup>"
            "<TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>"},
    )

    assert stack.runtime_version == "net9.0"
    assert stack.base_image == "mcr.microsoft.com/dotnet/sdk:9.0"
    assert "mcr.microsoft.com/dotnet/sdk:9.0" in render_dockerfile(stack)
    assert "mcr.microsoft.com/dotnet/aspnet:9.0" in render_dockerfile(stack)


def test_a_dotnet_project_without_a_linux_image_says_so():
    stack = detect_stack(
        ["Api/Api.csproj"],
        {"Api/Api.csproj": "<Project><PropertyGroup>"
            "<TargetFramework>net46</TargetFramework></PropertyGroup></Project>"},
    )

    assert stack.base_image == "mcr.microsoft.com/dotnet/sdk:8.0"
    assert ".NET Framework" in stack.runtime_note


def test_the_java_image_carries_the_version_the_project_builds_for():
    stack = detect_stack(
        ["pom.xml"],
        {"pom.xml": "<project><properties>"
            "<maven.compiler.release>21</maven.compiler.release>"
            "</properties></project>"},
    )

    assert stack.runtime_version == "21"
    assert stack.base_image == "eclipse-temurin:21-jdk"


def test_the_logs_name_the_places_the_failure_starts_at():
    logs = [
        "Traceback (most recent call last):",
        '  File "/app/main.py", line 42, in handler',
        "    raise ValueError(\"boom\")",
        "ValueError: boom",
    ]

    assert extract_code_references(logs) == [("/app/main.py", 42)]


def test_the_logs_of_every_runtime_name_their_places():
    assert extract_code_references(["at Object.<anonymous> (/app/src/server.js:12:9)"]) == [
        ("/app/src/server.js", 12)
    ]
    assert extract_code_references(["at com.example.Service.run(Service.java:87)"]) == [
        ("Service.java", 87)
    ]
    assert extract_code_references(["in /app/Program.cs:line 21"]) == [("/app/Program.cs", 21)]


def test_a_log_without_a_place_in_the_code_names_nothing():
    logs = ["GET https://example.com:8080/health returned 200 at 12:00:01"]

    assert extract_code_references(logs) == []


def test_the_observation_points_at_the_code_that_failed(tmp_path):
    from conftest import FakeAzureDevOps, FakeKubernetes

    from deploy_agent.config import Settings
    from deploy_agent.models import DeploymentRequest, RepositoryRef
    from deploy_agent.orchestrator import DeploymentAgent

    app = tmp_path / "app"
    app.mkdir()
    (app / "server.js").write_text(
        "const port = 3000;\nconst name = \"checkout\";\nthrow new Error(\"boom\");\n",
        encoding="utf-8",
    )
    kube = FakeKubernetes(
        states=[{"name": "checkout-1", "phase": "Running", "restarts": 2, "last_exit_code": 1}],
        log_lines=[
            "Traceback (most recent call last):",
            '  File "/app/server.js", line 3, in handler',
            "Error: boom",
        ],
    )
    agent = DeploymentAgent(Settings(), ado=FakeAzureDevOps(), kube=kube)
    plan = agent.plan(
        DeploymentRequest(
            repository=RepositoryRef(provider="local", url=str(app)),
            service_name="checkout",
            workspace_repository=RepositoryRef(
                provider="local", url="oumacavin/deployment-workspace", branch="main"
            ),
        )
    )
    job = agent.execute(plan, "reviewer")

    agent.observe(job)

    origin = [finding for finding in job.findings if finding.signature == "code_origin"]
    assert origin, "the observation did not point at the code"
    evidence = origin[0].evidence[0]
    assert "server.js:3" in evidence
    assert "throw new Error" in evidence
