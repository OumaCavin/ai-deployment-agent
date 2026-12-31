"""Tests for the local path in the portal.

The portal runs on the machine that holds the cluster, so it deploys a
plan of the local path itself: it builds the image, pushes it and applies
the manifests. A plan of the machine path is refused with the command that
deploys it.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from support import wait_for_job

PORTAL_SCRIPT = (
    __import__("pathlib").Path(__file__).resolve().parents[1]
    / "src"
    / "deploy_agent"
    / "portal"
    / "app.js"
)


class FakeCluster:
    """A cluster that answers every question the local path asks."""

    def __init__(self, settings=None, runner=None) -> None:
        self.settings = settings

    def contexts(self) -> list[str]:
        return ["kind-deploy-agent"]

    def current_context(self) -> str:
        return "kind-deploy-agent"

    def probe(self, args, context: str = "", namespace: str | None = None):
        return 0, "node/kind-deploy-agent-control-plane"

    def port_forward(
        self,
        service,
        namespace,
        local_port=8080,
        remote_port=80,
        context="",
    ):
        return 4321, ""
    def secret_keys(self, namespace, name):
        # The cluster cannot be read, so the agent stays silent about the
        # values the workload did not receive.
        return None

    def secret_sync_times(self, namespace, selector=None):
        # The driver says nothing, so the agent has no time to report.
        return []

    def pod_states(self, namespace, selector=None):
        return []

    def events(self, namespace, selector=None):
        return []

    def logs(self, namespace, pod, previous=False, tail=200):
        return ""

    def ingress_host(self, namespace, ingress):
        return "app.example.com"

    def run_admin(self, args, namespace=None):
        return "ok"


def _successful_steps(monkeypatch):
    def fake_run_steps(steps, runner=None, progress=None):
        transcript = [
            {
                "purpose": step.purpose,
                "command": " ".join(step.command),
                "returncode": 0,
                "output": "ok",
            }
            for step in steps
        ]
        return transcript, []

    monkeypatch.setattr("deploy_agent.local.run_steps", fake_run_steps)


class BusyPortCluster(FakeCluster):
    """A cluster whose tunnel cannot open the port."""

    def port_forward(
        self,
        service,
        namespace,
        local_port=8080,
        remote_port=80,
        context="",
    ):
        return 0, "Unable to listen on port 8080: bind: address already in use"


def _plan(client, sample_app, target: str = "local"):
    return client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(sample_app), "branch": "main"},
            "service_name": "hello-world",
            "namespace": "apps",
            "target": target,
        },
    )


def test_the_portal_deploys_a_plan_of_the_local_path(monkeypatch, tmp_path, sample_app):
    """The portal builds the image and applies the manifests itself."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    _successful_steps(monkeypatch)
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    response = client.post("/api/jobs", json={"approver": "cavin.otieno"})

    assert response.status_code == 200
    started = response.json()
    # The deployment goes on in the background, so the portal watches it
    # and reads it when it is over.
    assert started["status"] == "running"
    job = wait_for_job(client, started["id"])
    assert job["status"] == "deployed"
    assert job["extra"]["mode"] == "local"
    assert job["extra"]["namespace"] == "apps"
    assert job["extra"]["steps"]
    assert "port-forward" in job["extra"]["port_forward"]


def test_a_tunnel_that_does_not_open_hands_over_no_address(
    monkeypatch, tmp_path, sample_app
):
    """The port may belong to another deployment, so no address is given."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", BusyPortCluster)
    _successful_steps(monkeypatch)
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    response = client.post("/api/jobs", json={"approver": "cavin.otieno"})

    assert response.status_code == 200
    job = wait_for_job(client, response.json()["id"])
    assert job["live_url"] == ""
    summaries = [finding["summary"] for finding in job["findings"]]
    assert any("the tunnel to it did not open" in summary for summary in summaries)


def test_the_portal_refuses_a_plan_of_the_machine_path(tmp_path, sample_app):
    """The machine path is deployed over SSH, not from the browser."""
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app, target="vm").status_code == 200

    response = client.post("/api/jobs", json={"approver": "cavin.otieno"})

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "vm-deploy" in detail


def test_a_local_plan_demands_no_service_connection(tmp_path, sample_app):
    """The local path reads the source itself and applies the manifests itself."""
    app = create_app()
    client = TestClient(app)

    response = _plan(client, sample_app)

    assert response.status_code == 200
    findings = response.json()["findings"]
    assert not any("service connection" in finding for finding in findings)


def test_the_portal_script_starts_without_a_temporal_dead_zone(tmp_path):
    """Every element is bound before the first request carries the token."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    harness = tmp_path / "harness.js"
    harness.write_text(
        "const elements = {};\n"
        "globalThis.document = {\n"
        "  getElementById: (name) => {\n"
        "    if (!elements[name]) {\n"
        "      elements[name] = { value: \"\", textContent: \"\", className: \"\", addEventListener: () => {} };\n"
        "    }\n"
        "    return elements[name];\n"
        "  },\n"
        "};\n"
        "globalThis.window = { localStorage: { getItem: () => null, setItem: () => {} } };\n"
        "globalThis.fetch = async () => ({ ok: true, json: async () => ({ prompts: {} }) });\n"
        "require(process.argv[2]);\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [node, str(harness), str(PORTAL_SCRIPT)],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "before initialization" not in result.stderr


def test_the_portal_never_serves_a_stale_file(tmp_path, sample_app):
    """A pull and a restart must be enough to see the change."""
    app = create_app()
    client = TestClient(app)

    page = client.get("/")
    script = client.get("/static/app.js")

    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store, max-age=0"
    assert script.headers["cache-control"] == "no-store, max-age=0"


def test_the_portal_refuses_a_deployment_without_an_approver(
    monkeypatch, tmp_path, sample_app
):
    """The approver names the person who approved the change."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    _successful_steps(monkeypatch)
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    response = client.post("/api/jobs", json={"approver": ""})

    assert response.status_code == 400
    assert "approver" in response.json()["detail"]


def _describe_job(tmp_path, job) -> str:
    """Read what the portal writes for a reader, through the same script."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    harness = tmp_path / "harness.js"
    harness.write_text(
        "const elements = {};\n"
        "globalThis.document = {\n"
        "  getElementById: (name) => {\n"
        "    if (!elements[name]) {\n"
        "      elements[name] = { value: \"\", textContent: \"\", className: \"\", addEventListener: () => {} };\n"
        "    }\n"
        "    return elements[name];\n"
        "  },\n"
        "};\n"
        "globalThis.window = { localStorage: { getItem: () => null, setItem: () => {} } };\n"
        "globalThis.fetch = async () => ({ ok: true, json: async () => ({ prompts: {} }) });\n"
        "const portal = require(process.argv[2]);\n"
        "console.log(portal.describeJob(JSON.parse(process.argv[3])));\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [node, str(harness), str(PORTAL_SCRIPT), json.dumps(job)],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    return result.stdout


def _local_job(status: str, failures: list[str]) -> dict:
    return {
        "status": status,
        "live_url": "" if failures else "http://localhost:8080",
        "extra": {
            "mode": "local",
            "image": "localhost:5000/tour:20261207200455-11ccdf",
            "namespace": "default_t2",
            "cluster": "kind-deploy-agent",
            "port": 8080,
            "steps": [
                {
                    "purpose": "build the image",
                    "command": "docker build -t localhost:5000/tour:20261207200455-11ccdf",
                    "returncode": 0,
                },
                {
                    "purpose": "apply the manifests",
                    "command": "kubectl --context kind-kind-deploy-agent apply -f /tmp/k8s",
                    "returncode": 1 if failures else 0,
                },
            ],
            "failures": failures,
            "live_url_verified": not failures,
            "port_forward": (
                "kubectl --context kind-kind-deploy-agent port-forward"
                " service/tour -n default_t2 8080:80"
            ),
        },
    }


def test_the_form_does_not_demand_the_name_of_the_workload(tmp_path, sample_app):
    """The name may be left empty, so the browser may not require it."""
    app = create_app()
    client = TestClient(app)

    page = client.get("/")

    assert page.status_code == 200
    assert 'name="service" placeholder=' in page.text
    assert 'name="service" placeholder="hello-world" required' not in page.text


def test_the_panel_calls_a_failed_deployment_a_failure(tmp_path):
    """A deployment that failed is never described as a deployment."""
    text = _describe_job(
        tmp_path,
        _local_job("failed", ['apply the manifests: namespaces "default_t2" not found']),
    )

    assert "the deployment failed on the local cluster" in text
    assert 'namespaces "default_t2" not found' in text
    assert "the workload was deployed on the local cluster" not in text
    assert "Reach it with a port forward" not in text


def test_the_panel_names_the_address_of_a_deployed_workload(tmp_path):
    """A deployment that worked says so and names the address."""
    text = _describe_job(tmp_path, _local_job("deployed", []))

    assert "the workload was deployed on the local cluster" in text
    assert "the application answers at http://localhost:8080" in text

