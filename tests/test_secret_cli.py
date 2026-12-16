"""Tests for the commands that hold the values the application reads.

The values are asked for with a hidden input, or read from a file that
the operator names. They reach the cluster and nowhere else: not the
output of the command, not the plan and not the log.
"""

from __future__ import annotations

import json
import stat

from deploy_agent.cli import main


class FakeCluster:
    """A cluster that accepts a secret and reports no key."""

    def __init__(self, settings=None) -> None:
        self.executed: list[list[str]] = []

    def secret_keys(self, namespace, name):
        return []

    def secret_sync_times(self, namespace, selector=None):
        # The driver says nothing, so the agent has no time to report.
        return []

    def run_admin(self, args, namespace=None):
        self.executed.append(list(args))
        return "secret/tour-values created"


def _isolate(monkeypatch, tmp_path):
    """Keep the test away from the environment of the machine running it."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    for name in ("BITBUCKET_APP_PASSWORD", "BITBUCKET_REPOSITORY", "BITBUCKET_USERNAME"):
        monkeypatch.delenv(name, raising=False)


def _app(tmp_path):
    """An application that reads two values before it serves."""
    root = tmp_path / "tour"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps(
            {
                "name": "tour",
                "version": "1.0.0",
                "scripts": {"start": "node server.js"},
                "dependencies": {"express": "^4.18.0"},
            }
        ),
        encoding="utf-8",
    )
    (root / "server.js").write_text(
        "const express = require('express');\n"
        "const supabase = process.env.SUPABASE_URL;\n"
        "const stripe = process.env.STRIPE_SECRET_KEY;\n"
        "const app = express();\n"
        "app.listen(process.env.PORT || 3000);\n",
        encoding="utf-8",
    )
    return root


def _plan_file(monkeypatch, tmp_path):
    """Build a plan of the local path and return the file that holds it."""
    _isolate(monkeypatch, tmp_path)
    app = _app(tmp_path)
    plan_path = tmp_path / "plan.json"
    main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--service",
            "tour",
            "--namespace",
            "apps-tour",
            "--target",
            "local",
            "--output",
            str(plan_path),
        ]
    )
    return plan_path


def test_the_command_names_the_values_and_the_secret(monkeypatch, tmp_path, capsys):
    """The operator sees what the application reads before anything is done."""
    plan_path = _plan_file(monkeypatch, tmp_path)

    exit_code = main(["secret-show", "--plan", str(plan_path)])

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "SUPABASE_URL" in output
    assert "STRIPE_SECRET_KEY" in output
    assert "tour-values" in output
    assert "apps-tour" in output


def test_the_command_of_a_plan_without_values(monkeypatch, tmp_path, capsys):
    """An application that reads no value needs no secret."""
    plan_path = _plan_file(monkeypatch, tmp_path)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    plan["stack"]["startup_values"] = []
    plan_path.write_text(json.dumps(plan), encoding="utf-8")

    exit_code = main(["secret-show", "--plan", str(plan_path)])

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "reads no value" in output


def test_the_template_is_written_for_the_operator(monkeypatch, tmp_path, capsys):
    """The command writes a file with the names of the values."""
    plan_path = _plan_file(monkeypatch, tmp_path)
    output_path = tmp_path / "values.env"

    exit_code = main(
        ["secret-template", "--plan", str(plan_path), "--output", str(output_path)]
    )

    output = capsys.readouterr().out
    content = output_path.read_text(encoding="utf-8")
    assert exit_code == 0
    assert "SUPABASE_URL=" in content
    assert "STRIPE_SECRET_KEY=" in content
    # The file will hold the values of the application.
    assert stat.S_IMODE(output_path.stat().st_mode) == 0o600
    assert "no value at all" in output


def test_the_dry_run_touches_no_cluster(monkeypatch, tmp_path, capsys):
    """The dry run says what would happen and does nothing."""
    plan_path = _plan_file(monkeypatch, tmp_path)
    values_path = tmp_path / "values.env"
    values_path.write_text("SUPABASE_URL=https://example.supabase.co\n", encoding="utf-8")

    exit_code = main(
        [
            "secret-set",
            "--plan",
            str(plan_path),
            "--values-file",
            str(values_path),
            "--approver",
            "cavin.otieno",
            "--dry-run",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "would hold" in output
    assert "https://example.supabase.co" not in output


def test_the_secret_is_created_and_the_values_stay_out_of_the_output(
    monkeypatch, tmp_path, capsys
):
    """The values reach the cluster, and the reader of the command never sees them."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    plan_path = _plan_file(monkeypatch, tmp_path)
    values_path = tmp_path / "values.env"
    values_path.write_text(
        "SUPABASE_URL=https://example.supabase.co\n"
        "STRIPE_SECRET_KEY=sk_test_123\n",
        encoding="utf-8",
    )

    exit_code = main(
        [
            "secret-set",
            "--plan",
            str(plan_path),
            "--values-file",
            str(values_path),
            "--approver",
            "cavin.otieno",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "tour-values" in output
    assert "https://example.supabase.co" not in output
    assert "sk_test_123" not in output
    assert "not in the plan, the job record or the log" in output


def test_a_value_that_is_still_absent_is_named(monkeypatch, tmp_path, capsys):
    """A value the operator does not have yet is reported, not refused."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    plan_path = _plan_file(monkeypatch, tmp_path)
    values_path = tmp_path / "values.env"
    values_path.write_text("SUPABASE_URL=https://example.supabase.co\n", encoding="utf-8")

    exit_code = main(
        [
            "secret-set",
            "--plan",
            str(plan_path),
            "--values-file",
            str(values_path),
            "--approver",
            "cavin.otieno",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "STRIPE_SECRET_KEY" in output
    assert "still absent" in output


def test_the_secret_needs_an_approver(monkeypatch, tmp_path, capsys):
    """The approver names the person who accepted the change."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    plan_path = _plan_file(monkeypatch, tmp_path)
    values_path = tmp_path / "values.env"
    values_path.write_text("SUPABASE_URL=https://example.supabase.co\n", encoding="utf-8")

    exit_code = main(
        [
            "secret-set",
            "--plan",
            str(plan_path),
            "--values-file",
            str(values_path),
            "--approver",
            "",
        ]
    )

    assert exit_code == 2
    assert "approver" in capsys.readouterr().err


def test_a_file_without_a_value_creates_nothing(monkeypatch, tmp_path, capsys):
    """An empty file leaves the cluster alone."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    plan_path = _plan_file(monkeypatch, tmp_path)
    values_path = tmp_path / "values.env"
    values_path.write_text("# nothing here\n", encoding="utf-8")

    exit_code = main(
        [
            "secret-set",
            "--plan",
            str(plan_path),
            "--values-file",
            str(values_path),
            "--approver",
            "cavin.otieno",
        ]
    )

    assert exit_code == 2
    assert "no value was supplied" in capsys.readouterr().err

def test_an_input_that_ends_early_says_what_to_do(monkeypatch, tmp_path, capsys):
    """The operator is told to name a file, and not shown a trace."""
    import io

    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    plan_path = _plan_file(monkeypatch, tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))

    exit_code = main(
        [
            "secret-set",
            "--plan",
            str(plan_path),
            "--approver",
            "cavin.otieno",
        ]
    )

    assert exit_code == 2
    error = capsys.readouterr().err
    assert "the values were not entered" in error
    assert "--values-file" in error

def test_a_value_the_operator_declares_reaches_the_workload(
    monkeypatch, tmp_path, capsys
):
    """A value the detector cannot see is a value the application reads."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    plan_path = _plan_file(monkeypatch, tmp_path)
    values_path = tmp_path / "values.env"
    values_path.write_text(
        "SUPABASE_URL=https://example.supabase.co\n"
        "SENTRY_DSN=https://key@sentry.example.com/1\n",
        encoding="utf-8",
    )

    exit_code = main(
        [
            "secret-set",
            "--plan",
            str(plan_path),
            "--values-file",
            str(values_path),
            "--approver",
            "cavin.otieno",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "SENTRY_DSN" in output
    assert "Deploy again" in output
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan["request"]["declared_values"] == ["SENTRY_DSN"]
    assert "SENTRY_DSN" in plan["stack"]["startup_values"]
    assert "SENTRY_DSN" in plan["artifacts"]["manifests"]["k8s/deployment.yaml"]
    # The value itself is nowhere in the plan.
    assert "https://key@sentry.example.com/1" not in plan_path.read_text(encoding="utf-8")
