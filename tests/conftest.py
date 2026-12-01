"""Shared fixtures and fakes for the test suite."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from deploy_agent.config import AzureDevOpsSettings, KubernetesSettings, Settings
from deploy_agent.integrations.azure_devops import AzureDevOpsClient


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


class FakeKubernetes:
    """Returns canned cluster signals."""

    def __init__(
        self, states=None, event_messages=None, log_lines=None, host="app.example.com"
    ) -> None:
        self.states = states if states is not None else []
        self.event_messages = event_messages if event_messages is not None else []
        self.log_lines = log_lines if log_lines is not None else []
        self.host = host
        self.executed: list[list[str]] = []

    def pod_states(self, namespace, selector=None):
        return list(self.states)

    def events(self, namespace, selector=None):
        return list(self.event_messages)

    def logs(self, namespace, pod, previous=False, tail=200):
        return "\n".join(self.log_lines)

    def ingress_host(self, namespace, ingress):
        return self.host

    def run_admin(self, args, namespace=None):
        self.executed.append(list(args))
        return "ok"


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
        kubernetes=KubernetesSettings(namespace="default"),
    )


@pytest.fixture()
def azure_devops_client() -> AzureDevOpsClient:
    return AzureDevOpsClient(
        AzureDevOpsSettings(organization="example-org", project="example-project", pat="secret-token")
    )
