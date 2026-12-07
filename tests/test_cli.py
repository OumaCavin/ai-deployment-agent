"""Tests for the command line interface."""

from __future__ import annotations

import json

from deploy_agent.cli import main

BITBUCKET_VARIABLES = ("BITBUCKET_APP_PASSWORD", "BITBUCKET_REPOSITORY", "BITBUCKET_USERNAME")


def _isolate(monkeypatch, tmp_path):
    """Keep the test away from the environment of the machine running it."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    for name in BITBUCKET_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def _sample_app(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "package.json").write_text(
        json.dumps(
            {
                "name": "hello-world",
                "version": "1.0.0",
                "scripts": {"start": "node server.js"},
                "dependencies": {"express": "^4.18.0"},
            }
        ),
        encoding="utf-8",
    )
    (app / "server.js").write_text(
        "const express = require('express');\nconst app = express();\n"
        "app.listen(process.env.PORT || 3000);\n",
        encoding="utf-8",
    )
    return app


def test_doctor_reports_a_missing_credential(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)

    exit_code = main(["doctor"])

    output = capsys.readouterr().out
    assert exit_code == 1
    assert "not configured" in output
    assert "ready to plan against Bitbucket: no" in output


def test_doctor_reports_a_present_credential_without_printing_it(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("BITBUCKET_APP_PASSWORD", "s3cret-value")

    exit_code = main(["doctor"])

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "ready to plan against Bitbucket: yes" in output
    assert "s3cret-value" not in output


def test_the_plan_carries_the_target_environment_of_the_machine(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("ENVIRONMENT", "Development")
    app = _sample_app(tmp_path)
    plan_path = tmp_path / "plan.json"

    main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--service",
            "hello-world",
            "--output",
            str(plan_path),
        ]
    )

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan["request"]["target_environment"] == "Development"


def test_the_service_name_may_be_left_out(monkeypatch, tmp_path, capsys):
    """The name of the repository becomes the name of the workload."""
    _isolate(monkeypatch, tmp_path)
    app = _sample_app(tmp_path)
    plan_path = tmp_path / "plan.json"

    exit_code = main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--output",
            str(plan_path),
        ]
    )

    assert exit_code == 0
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan["request"]["service_name"] == "app"


def test_a_namespace_the_cluster_would_refuse_is_reported(
    monkeypatch, tmp_path, capsys
):
    """The namespace is checked while the plan is written."""
    _isolate(monkeypatch, tmp_path)
    app = _sample_app(tmp_path)

    exit_code = main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--service",
            "hello-world",
            "--namespace",
            "default_t2",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "not a name Kubernetes accepts" in captured.err
    assert "Traceback" not in captured.err


def test_the_target_environment_can_be_stated(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("ENVIRONMENT", "Development")
    app = _sample_app(tmp_path)
    plan_path = tmp_path / "plan.json"

    main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--service",
            "hello-world",
            "--target-environment",
            "staging",
            "--output",
            str(plan_path),
        ]
    )

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan["request"]["target_environment"] == "staging"


def test_doctor_reports_the_advisory_language_model(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("AZURE_OPENAI_API_BASE", "https://example.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "azure-key")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_NAME", "gpt-4.1")

    main(["doctor"])

    output = capsys.readouterr().out
    assert "azure" in output
    assert "gpt-4.1" in output
    assert "azure-key" not in output


def test_the_cli_reads_credentials_from_an_environment_file(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / ".env"))
    (tmp_path / ".env").write_text("BITBUCKET_APP_PASSWORD=s3cret-value\n", encoding="utf-8")

    exit_code = main(["doctor"])

    assert exit_code == 0
    assert "s3cret-value" not in capsys.readouterr().out


def test_plan_without_credentials_reports_the_remedy(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)

    exit_code = main(
        [
            "plan",
            "--repo",
            "https://bitbucket.org/oumacavin/hello-world",
            "--service",
            "hello-world",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "Bitbucket credentials are not configured" in captured.err
    assert "BITBUCKET_APP_PASSWORD" in captured.err
    assert "Traceback" not in captured.err


def test_plan_works_for_a_local_repository_without_credentials(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    app = _sample_app(tmp_path)

    exit_code = main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--service",
            "hello-world",
            "--namespace",
            "apps",
            "--host",
            "app.example.com",
        ]
    )

    assert exit_code == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["stack"]["language"] == "node"
