"""Tests for the health route and the declared dependencies.

The readiness probe has to point at a path the application answers, and a
container that requires a module the image does not install exits at once.
Both are read from the repository before the image is built.
"""

from __future__ import annotations

import json

from deploy_agent.cli import main
from deploy_agent.detection import detect_stack
from deploy_agent.generators.kubernetes import render_manifests
from deploy_agent.models import DeploymentRequest, RepositoryRef


def _package(**extra):
    values = {"name": "app", "version": "1.0.0", "scripts": {"start": "node server.js"}}
    values.update(extra)
    return json.dumps(values)


def _request():
    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url="/tmp/app"),
        service_name="app",
        namespace="apps",
        target="local",
    )


def test_the_health_route_is_read_from_the_source():
    contents = {
        "package.json": _package(),
        "server.js": "app.get('/api/health', (req, res) => res.send('ok'));",
    }

    stack = detect_stack(list(contents), contents)

    assert stack.health_path == "/api/health"
    assert any("health route" in item for item in stack.evidence)


def test_the_health_route_of_a_dotnet_application():
    contents = {"Program.cs": 'app.MapGet("/health", () => Results.Ok());'}

    stack = detect_stack(list(contents), contents)

    assert stack.health_path == "/health"


def test_a_route_that_is_not_a_health_route_is_not_taken():
    contents = {
        "package.json": _package(),
        "server.js": "app.get('/delivery', (req, res) => res.send('ok'));",
    }

    stack = detect_stack(list(contents), contents)

    assert stack.health_path == ""


def test_a_repository_with_a_health_route_is_probed_on_that_route():
    contents = {
        "package.json": _package(),
        "server.js": "app.get('/api/health', (req, res) => res.send('ok'));",
    }
    stack = detect_stack(list(contents), contents)

    manifest = render_manifests(_request(), stack, "app", "tag")["k8s/deployment.yaml"]

    assert "path: /api/health" in manifest
    assert "tcpSocket" not in manifest


def test_a_repository_without_a_health_route_is_probed_on_the_port():
    contents = {
        "package.json": _package(),
        "server.js": "app.listen(3000);",
    }
    stack = detect_stack(list(contents), contents)

    manifest = render_manifests(_request(), stack, "app", "tag")["k8s/deployment.yaml"]

    assert "tcpSocket" in manifest
    assert "httpGet" not in manifest


def test_the_health_route_of_a_dotnet_application_is_read(tmp_path, capsys):
    """The source of a .NET application is read, so its route is found."""
    app = tmp_path / "app"
    app.mkdir()
    (app / "CatalogService.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>",
        encoding="utf-8",
    )
    (app / "Program.cs").write_text(
        'app.MapGet("/health", () => Results.Ok());', encoding="utf-8"
    )

    main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--target",
            "local",
            "--service",
            "catalog-service",
        ]
    )

    plan = json.loads(capsys.readouterr().out)

    assert plan["stack"]["health_path"] == "/health"


def test_a_module_the_manifest_does_not_declare_is_named():
    contents = {
        "package.json": _package(dependencies={"express": "^4.18.0"}),
        "server.js": "require('@supabase/supabase-js');\nrequire('express');",
    }

    stack = detect_stack(list(contents), contents)

    assert stack.missing_dependencies == ["@supabase/supabase-js"]


def test_a_built_in_module_is_not_a_missing_dependency():
    contents = {
        "package.json": _package(),
        "server.js": "const fs = require('fs');\nconst path = require('path');",
    }

    stack = detect_stack(list(contents), contents)

    assert stack.missing_dependencies == []


def test_the_plan_names_the_module_the_manifest_does_not_declare(tmp_path, capsys):
    """The container would exit at once, so the plan says so first."""
    app = tmp_path / "app"
    app.mkdir()
    (app / "package.json").write_text(
        _package(dependencies={"express": "^4.18.0"}), encoding="utf-8"
    )
    (app / "server.js").write_text(
        "require('@supabase/supabase-js');\n", encoding="utf-8"
    )

    main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--target",
            "local",
            "--service",
            "app",
        ]
    )

    plan = json.loads(capsys.readouterr().out)

    assert any("supabase" in finding for finding in plan["findings"])

