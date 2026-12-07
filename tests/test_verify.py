"""Tests for the verification of a deployment.

The agent checks what an operator would otherwise do by hand: the artifacts
pass the practices of the platform, the repository generates the same
artifacts again, the committed files are the artifacts of the plan and the
workload answers.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from deploy_agent.models import DeploymentPlan, DeploymentRequest, RepositoryRef
from deploy_agent.verify import (
    compare_artifacts,
    conformance_findings,
    normalise,
    verify,
)


def _plan(tag: str = "20261207050923-c89834") -> DeploymentPlan:
    """Return a plan of a small .NET application."""
    request = DeploymentRequest(
        repository=RepositoryRef(provider="bitbucket", url="https://bitbucket.org/oumacavin/app"),
        service_name="app",
        target="local",
        namespace="apps",
        image_repository="app",
    )
    artifacts = {
        "Dockerfile": (
            "FROM mcr.microsoft.com/dotnet/sdk:9.0 AS build" + chr(10)
            + "WORKDIR /src" + chr(10)
            + "COPY . ." + chr(10)
            + "RUN dotnet publish -c Release -o /app" + chr(10)
            + chr(10)
            + "FROM mcr.microsoft.com/dotnet/aspnet:9.0 AS runtime" + chr(10)
            + "USER app" + chr(10)
            + "EXPOSE 8080" + chr(10)
            + "CMD [\"sh\", \"-c\", \"dotnet App.dll\"]" + chr(10)
        ),
        "azure-pipelines.yaml": (
            "trigger:" + chr(10)
            + "  branches:" + chr(10)
            + "    include:" + chr(10)
            + "      - main" + chr(10)
            + "resources:" + chr(10)
            + "  repositories:" + chr(10)
            + "    - repository: source" + chr(10)
            + "      type: bitbucket" + chr(10)
            + "      endpoint: bitbucket-cloud" + chr(10)
            + "      name: oumacavin/app" + chr(10)
            + "      ref: refs/heads/main" + chr(10)
            + "variables:" + chr(10)
            + "  imageRepository: app" + chr(10)
            + "  imageTag: \"" + tag + "\"" + chr(10)
            + "stages:" + chr(10)
            + "- stage: Build" + chr(10)
            + "  jobs:" + chr(10)
            + "  - job: BuildImage" + chr(10)
            + "    steps:" + chr(10)
            + "    - checkout: self" + chr(10)
            + "      path: workspace" + chr(10)
            + "      persistCredentials: false" + chr(10)
            + "    - task: Docker@2" + chr(10)
            + "      inputs:" + chr(10)
            + "        command: login" + chr(10)
            + "        containerRegistry: local-registry" + chr(10)
            + "    - task: Docker@2" + chr(10)
            + "      inputs:" + chr(10)
            + "        command: buildAndPush" + chr(10)
            + "        containerRegistry: local-registry" + chr(10)
            + "        repository: $(imageRepository)" + chr(10)
            + "        tags: $(imageTag)" + chr(10)
            + "- stage: Deploy" + chr(10)
            + "  dependsOn: Build" + chr(10)
            + "  jobs:" + chr(10)
            + "  - job: DeployManifests" + chr(10)
            + "    steps:" + chr(10)
            + "    - task: KubernetesManifest@1" + chr(10)
            + "      inputs:" + chr(10)
            + "        action: deploy" + chr(10)
            + "        manifests: |" + chr(10)
            + "          workspace/k8s/deployment.yaml" + chr(10)
        ),
        "k8s/deployment.yaml": (
            "kind: Deployment" + chr(10)
            + "spec:" + chr(10)
            + "  template:" + chr(10)
            + "    spec:" + chr(10)
            + "      containers:" + chr(10)
            + "      - name: app" + chr(10)
            + "        image: localhost:5000/app:" + tag + chr(10)
        ),
    }
    from deploy_agent.models import GeneratedArtifacts, StackSpec

    return DeploymentPlan(
        id="plan-1",
        request=request,
        stack=StackSpec(
            language="dotnet",
            framework="dotnet",
            runtime_version="net9.0",
            base_image="mcr.microsoft.com/dotnet/sdk:9.0",
            start_command="dotnet App.dll",
            port=8080,
            evidence=["app.csproj"],
        ),
        artifacts=GeneratedArtifacts(
            dockerfile=artifacts["Dockerfile"],
            pipeline_yaml=artifacts["azure-pipelines.yaml"],
            manifests={"k8s/deployment.yaml": artifacts["k8s/deployment.yaml"]},
        ),
        findings=[],
    )


class _Agent:
    """A stand in for the agent, which plans again on request."""

    def __init__(self, plan):
        self.plan_to_return = plan
        self.calls = 0

    def plan(self, request, token=""):
        self.calls += 1
        return self.plan_to_return


def test_the_image_tag_is_not_part_of_the_result_that_is_reproduced():
    left = "image: localhost:5000/app:20261207050923-c89834"
    right = "image: localhost:5000/app:20261207120000-aaaaaa"

    assert normalise(left) == normalise(right)
    assert compare_artifacts({"a": left}, {"a": right}) == []


def test_a_repository_that_reproduces_the_plan_passes():
    plan = _plan()
    agent = _Agent(_plan(tag="20261207120000-aaaaaa"))

    report = verify(agent, plan)

    assert report.ok
    names = [check.name for check in report.checks]
    assert "the repository reproduces the plan" in names
    assert "the stack is detected the same way" in names


def test_a_repository_that_drifts_is_reported_with_the_file():
    plan = _plan()
    other = _plan(tag="20261207120000-aaaaaa")
    other.artifacts.dockerfile = "FROM scratch"
    agent = _Agent(other)

    report = verify(agent, plan)

    assert not report.ok
    failed = [check for check in report.checks if not check.ok]
    assert len(failed) == 1
    assert "Dockerfile differs" in failed[0].evidence


def test_the_committed_files_are_compared_with_the_plan(tmp_path):
    plan = _plan()
    folder = tmp_path / "app"
    folder.mkdir()
    (folder / "Dockerfile").write_text(plan.artifacts.dockerfile, encoding="utf-8")

    report = verify(_Agent(_plan()), plan, destination=tmp_path)

    committed = [
        check for check in report.checks if check.name.startswith("the committed files")
    ][0]
    assert not committed.ok
    assert any("azure-pipelines.yaml is not in" in line for line in committed.evidence)


def test_a_deviation_is_reported_by_the_conformance_checks():
    plan = _plan()
    plan.artifacts.dockerfile = "FROM scratch" + chr(10) + "RUN echo"

    findings = conformance_findings(plan)

    assert findings
    assert any("root" in finding or "account" in finding for finding in findings)


def _serve(handler):
    """Run a small HTTP server in a thread and return its address."""
    server = HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}/"


def test_the_workload_is_probed_and_the_answer_is_reported():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the name of the base class
            body = b'{"status":"healthy"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    server, url = _serve(Handler)
    try:
        report = verify(_Agent(_plan()), _plan(), url=url, timeout=5.0)
    finally:
        server.shutdown()

    probe = [check for check in report.checks if check.name == "the workload answers"][0]
    assert probe.ok
    assert "answered with 200" in probe.detail
    assert any("healthy" in line for line in probe.evidence)


def test_a_workload_that_does_not_answer_is_reported():
    report = verify(_Agent(_plan()), _plan(), url="http://127.0.0.1:9/none", timeout=2.0)

    probe = [check for check in report.checks if check.name == "the workload answers"][0]
    assert not probe.ok
    assert "did not answer" in probe.detail


def test_the_report_carries_the_checks_of_every_kind():
    report = verify(_Agent(_plan()), _plan())

    payload = report.as_dict()
    assert payload["ok"] is True
    assert json.dumps(payload)

def test_a_file_of_an_earlier_plan_is_reported(tmp_path):
    """A leftover of an earlier publication is drift as well."""
    plan = _plan()
    folder = tmp_path / "app"
    (folder / "k8s").mkdir(parents=True)
    for name, content in plan.artifacts.as_file_map().items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (folder / "k8s" / "ingress.yaml").write_text("kind: Ingress" + chr(10), encoding="utf-8")

    report = verify(_Agent(_plan()), plan, destination=tmp_path)

    committed = [
        check for check in report.checks if check.name.startswith("the committed files")
    ][0]
    assert not committed.ok
    assert any(
        "k8s/ingress.yaml" in line and "not an artifact of the plan" in line
        for line in committed.evidence
    )

