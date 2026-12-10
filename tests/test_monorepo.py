"""Tests for a repository that holds its application in a folder.

A repository may carry an API and a frontend side by side. The agent
has to find the application it deploys, build that folder alone, keep
the credentials of the repository out of the image, and report the
values the application reads before it serves.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from deploy_agent.detection import detect_stack
from deploy_agent.generators import (
    render_dockerfile,
    render_dockerignore,
    render_manifests,
    render_nginx_config,
    render_pipeline,
)
from deploy_agent.models import (
    DeploymentRequest,
    RepositoryRef,
    ServiceConnectionRefs,
    StackSpec,
)

BACKEND_PACKAGE = {
    "name": "telemedicine-backend",
    "version": "1.0.0",
    "main": "app.js",
    "scripts": {"start": "node app.js", "dev": "nodemon app.js"},
    "dependencies": {"express": "^4.21.1", "sequelize": "^6.37.5"},
}

FRONTEND_PACKAGE = {
    "name": "telemedicine-frontend",
    "private": True,
    "scripts": {"start": "react-scripts start", "build": "react-scripts build"},
    "dependencies": {"react": "^18.3.1", "react-scripts": "5.0.1"},
}


def _monorepo(tmp_path: Path) -> Path:
    """A repository with an API and a frontend, and an environment file."""
    root = tmp_path / "telemedicine-project"
    backend = root / "backend"
    frontend = root / "frontend"
    backend.mkdir(parents=True)
    frontend.mkdir(parents=True)

    (backend / "package.json").write_text(json.dumps(BACKEND_PACKAGE), encoding="utf-8")
    (backend / "package-lock.json").write_text("{}", encoding="utf-8")
    (backend / "app.js").write_text(
        "const express = require('express');\n"
        "const app = express();\n"
        "const PORT = process.env.PORT || 5000;\n"
        "app.listen(PORT);\n",
        encoding="utf-8",
    )
    (backend / "config.js").write_text(
        "const helmet = require('helmet');\n"
        "const pool = new Pool({ password: process.env.DB_PASS });\n",
        encoding="utf-8",
    )
    (backend / ".env").write_text("DB_PASS=secret-value\n", encoding="utf-8")

    (frontend / "package.json").write_text(json.dumps(FRONTEND_PACKAGE), encoding="utf-8")
    (frontend / "index.js").write_text("createRoot(document.getElementById('root'));\n", encoding="utf-8")
    return root


def _files(root: Path) -> list[str]:
    return [
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.parts
    ]


def _contents(root: Path) -> dict[str, str]:
    contents = {}
    for relative in _files(root):
        name = relative.split("/")[-1]
        if name in {"package.json", "package-lock.json", "app.js", "index.js", "config.js"}:
            contents[relative] = (root / relative).read_text(encoding="utf-8")
    return contents


def _request(root: Path) -> DeploymentRequest:
    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(root), branch="main"),
        service_name="telemedicine-backend",
        namespace="apps",
        image_repository="telemedicine-backend",
        service_connections=ServiceConnectionRefs(
            source="bitbucket-cloud", registry="acr", cluster="aks"
        ),
    )


def test_the_application_in_a_folder_of_the_repository_is_detected(tmp_path):
    root = _monorepo(tmp_path)

    stack = detect_stack(_files(root), _contents(root))

    assert stack.language == "node"
    assert stack.framework == "express"
    assert stack.app_root == "backend"
    assert stack.port == 5000
    assert stack.confidence == "high"
    assert stack.start_command == "npm start"
    assert stack.install_command == "npm ci"


def test_the_application_that_serves_a_request_is_the_one_that_is_deployed(tmp_path):
    root = _monorepo(tmp_path)

    stack = detect_stack(_files(root), _contents(root))

    assert stack.other_apps == ["frontend"]
    assert "backend/package.json" in stack.evidence


def test_a_manifest_at_the_root_of_the_repository_wins_over_a_folder(tmp_path):
    root = tmp_path / "application"
    (root / "folder").mkdir(parents=True)
    (root / "package.json").write_text(json.dumps(BACKEND_PACKAGE), encoding="utf-8")
    (root / "folder" / "package.json").write_text(json.dumps(FRONTEND_PACKAGE), encoding="utf-8")

    stack = detect_stack(_files(root), _contents(root))

    assert stack.app_root == ""
    assert stack.other_apps == ["folder"]


def test_the_modules_the_source_requires_are_reported(tmp_path):
    root = _monorepo(tmp_path)

    stack = detect_stack(_files(root), _contents(root))

    assert stack.missing_dependencies == ["helmet"]


def test_the_values_the_application_reads_at_startup_are_reported(tmp_path):
    root = _monorepo(tmp_path)

    stack = detect_stack(_files(root), _contents(root))

    assert stack.startup_values == ["DB_PASS"]


def test_the_container_file_builds_the_folder_of_the_application(tmp_path):
    root = _monorepo(tmp_path)
    stack = detect_stack(_files(root), _contents(root))

    dockerfile = render_dockerfile(stack)

    assert "COPY backend/package.json backend/package-lock.json ./" in dockerfile
    assert "COPY backend/ ./" in dockerfile
    assert "EXPOSE 5000" in dockerfile
    assert "ENV PORT=5000" in dockerfile


def test_the_build_context_excludes_the_environment_files(tmp_path):
    root = _monorepo(tmp_path)
    stack = detect_stack(_files(root), _contents(root))

    ignore = render_dockerignore(stack)

    assert ".env" in ignore
    assert "**/.env" in ignore
    assert "node_modules" in ignore


def test_the_build_context_excludes_the_other_applications(tmp_path):
    root = _monorepo(tmp_path)
    stack = detect_stack(_files(root), _contents(root))

    ignore = render_dockerignore(stack)

    assert "frontend/" in ignore


def test_the_build_context_excludes_the_descriptor_of_another_provider():
    """The descriptor of a platform holds its credentials."""
    stack = StackSpec(language="node", framework="express", port=3000)

    ignore = render_dockerignore(stack)

    assert "fly.toml" in ignore
    assert "railway.toml" in ignore
    assert "render.yaml" in ignore


def test_the_workload_names_the_secret_of_the_startup_values(tmp_path):
    root = _monorepo(tmp_path)
    stack = detect_stack(_files(root), _contents(root))

    manifests = render_manifests(_request(root), stack, "telemedicine-backend", "tag")
    deployment = yaml.safe_load(manifests["k8s/deployment.yaml"])
    environment = deployment["spec"]["template"]["spec"]["containers"][0]["env"]

    values = [entry for entry in environment if entry["name"] == "DB_PASS"]
    assert values, environment
    reference = values[0]["valueFrom"]["secretKeyRef"]
    assert reference["name"] == "telemedicine-backend-values"
    assert reference["key"] == "DB_PASS"
    assert reference["optional"] is True


def test_the_server_of_a_repository_without_a_runtime_listens_on_the_port_of_the_plan():
    stack = StackSpec(language="unknown", framework="unknown", port=5000, confidence="low")

    dockerfile = render_dockerfile(stack)
    config = render_nginx_config(stack.port)

    assert "listen 5000;" in config
    assert "deploy-agent.nginx.conf" in dockerfile
    assert "EXPOSE 5000" in dockerfile


def test_the_pipeline_applies_the_manifests_that_the_plan_holds(tmp_path):
    root = _monorepo(tmp_path)
    stack = detect_stack(_files(root), _contents(root))
    manifests = render_manifests(_request(root), stack, "telemedicine-backend", "tag")

    pipeline = render_pipeline(
        _request(root),
        stack,
        image_repository="telemedicine-backend",
        image_tag="tag",
        source_endpoint="bitbucket-cloud",
        registry_endpoint="acr",
        cluster_endpoint="aks",
        manifests=sorted(manifests),
    )
    parsed = yaml.safe_load(pipeline)
    step = [
        item
        for item in parsed["stages"][1]["jobs"][0]["steps"]
        if item.get("task") == "KubernetesManifest@1"
    ][0]

    applied = step["inputs"]["manifests"].split()
    assert "workspace/k8s/deployment.yaml" in applied
    assert "workspace/k8s/service.yaml" in applied
    assert "workspace/k8s/ingress.yaml" not in applied
