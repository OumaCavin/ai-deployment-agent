"""Shared fixtures and fakes for the test suite."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from deploy_agent.config import AzureDevOpsSettings, LocalSettings, Settings
from deploy_agent.integrations.azure_devops import AzureDevOpsClient


@pytest.fixture(autouse=True)
def isolated_ledger(tmp_path_factory, monkeypatch):
    """Keep the history of a test run out of the working tree.

    The agent writes every deployment to the ledger and every decision to
    the trail of the audit, and the tests run deployments of their own, so
    the files of a test run live in a temporary folder and never in the
    repository of the agent.
    """
    folder = tmp_path_factory.mktemp("ledger")
    path = folder / "deployments.jsonl"
    monkeypatch.setenv("DEPLOY_AGENT_DEPLOYMENT_LEDGER", str(path))
    monkeypatch.setenv("DEPLOY_AGENT_AUDIT_LOG", str(folder / "audit" / "agent.log"))
    return path


class FakeAzureDevOps:
    """Records the calls the orchestrator makes against Azure DevOps."""

    def __init__(self) -> None:
        self.pipelines: list[dict] = []
        self.runs: list[dict] = []
        self.build_result = {"status": "completed", "result": "succeeded"}

    def create_pipeline(self, *, name, folder, yaml_path, repository):
        self.pipelines.append(
            {"name": name, "folder": folder, "yaml_path": yaml_path, "repository": repository}
        )
        return {"id": 42, "name": name}

    def run_pipeline(self, *, pipeline_id, source_repository=None, variables=None):
        self.runs.append(
            {"pipeline_id": pipeline_id, "source_repository": source_repository, "variables": variables}
        )
        return {"id": 99, "state": "inProgress"}

    def get_build(self, build_id):
        return dict(self.build_result)

    def get_run(self, pipeline_id, run_id):
        return {"state": "completed", "result": "succeeded"}

class FakeKubernetes:
    """Returns canned cluster signals."""

    def __init__(
        self,
        states=None,
        event_messages=None,
        log_lines=None,
        host="app.example.com",
        secret_keys=None,
        sync_times=None,
        rollout=None,
    ) -> None:
        self.states = states if states is not None else []
        self.event_messages = event_messages if event_messages is not None else []
        self.log_lines = log_lines if log_lines is not None else []
        self.host = host
        # The rollout of the deployment, as the cluster reports it.
        self.rollout = rollout if rollout is not None else {}
        self.executed: list[list[str]] = []
        # The names of the keys a secret holds, per secret. None means
        # the cluster cannot be read, and the agent stays silent.
        self.keys = secret_keys
        # The times the driver synced the secrets of the pods.
        self.sync_times = sync_times if sync_times is not None else []

    def probe(self, args, context: str = "", namespace: str | None = None):
        return 0, ""

    def contexts(self):
        return ["kind-deploy-agent"]

    def current_context(self) -> str:
        return "kind-deploy-agent"

    def secret_keys(self, namespace, name):
        if self.keys is None:
            return None
        return list(self.keys.get(name, []))

    def secret_sync_times(self, namespace, selector=None):
        return list(self.sync_times)

    def pod_states(self, namespace, selector=None):
        return list(self.states)

    def deployment_state(self, namespace, deployment=None):
        return dict(self.rollout)

    def events(self, namespace, selector=None):
        return list(self.event_messages)

    def logs(self, namespace, pod, previous=False, tail=200):
        return "\n".join(self.log_lines)

    def ingress_host(self, namespace, ingress):
        return self.host

    def run_admin(self, args, namespace=None):
        self.executed.append(list(args))
        return "ok"


@pytest.fixture(autouse=True)
def answered_workload(monkeypatch):
    """Let the tests run without a workload on the other side of a tunnel.

    The agent waits for the application to answer before it reports an
    address, so a test that deploys needs an answer that never comes
    from the network.
    """
    monkeypatch.setattr(
        "deploy_agent.orchestrator.wait_for_url",
        lambda url, timeout=60.0, interval=1.0: (True, "the workload answered with 200"),
    )


@pytest.fixture()
def sample_app(tmp_path: Path) -> Path:
    """A minimal Node application used as a detection fixture."""
    root = tmp_path / "hello-world"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps(
            {
                "name": "hello-world",
                "version": "1.0.0",
                "scripts": {"start": "node server.js", "build": "echo build"},
                "dependencies": {"express": "^4.18.0"},
                "engines": {"node": "20"},
            }
        ),
        encoding="utf-8",
    )
    (root / "server.js").write_text(
        "const express = require('express');\nconst app = express();\n"
        "const port = process.env.PORT || 3000;\napp.listen(port);\n",
        encoding="utf-8",
    )
    return root


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        azure_devops=AzureDevOpsSettings(
            organization="example-org", project="example-project", pat="secret-token"
        ),
        local=LocalSettings(namespace="default"),
    )


@pytest.fixture()
def azure_devops_client() -> AzureDevOpsClient:
    return AzureDevOpsClient(
        AzureDevOpsSettings(organization="example-org", project="example-project", pat="secret-token")
    )
