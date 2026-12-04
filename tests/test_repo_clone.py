"""Tests for the clone of a repository into a checkout of the workspace.

The workspace repository holds the generated artifacts, and it has to be a
git checkout before the artifacts can be committed and pushed. The
credential travels through an askpass helper, so it reaches neither the
address of the clone, nor the arguments of a process, nor the history of
the shell.
"""

from __future__ import annotations

import os
import subprocess

from deploy_agent import cli
from deploy_agent.cli import main
from deploy_agent.integrations import git


def _isolate(monkeypatch, tmp_path):
    """Keep the test away from the environment of the machine running it."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    for name in ("BITBUCKET_APP_PASSWORD", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(name, raising=False)


def _fake_clone(captured):
    def clone(url, branch, destination, username="", token="", **kwargs):
        captured["url"] = url
        captured["branch"] = branch
        captured["destination"] = destination
        captured["username"] = username
        captured["token"] = token
        return subprocess.CompletedProcess(["git"], 0, "", "")

    return clone


def test_the_clone_carries_the_credential_out_of_the_command(
    monkeypatch, tmp_path, capsys
):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("BITBUCKET_APP_PASSWORD", "s3cret-value")
    captured = {}
    monkeypatch.setattr(git, "clone", _fake_clone(captured))
    monkeypatch.setattr(git, "branch_of", lambda destination, runner=None: "main")

    exit_code = main(
        [
            "repo-clone",
            "--repo",
            "https://bitbucket.org/oumacavin/deployment-workspace",
            "--destination",
            str(tmp_path / "workspace"),
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert captured["url"] == (
        "https://bitbucket.org/oumacavin/deployment-workspace.git"
    )
    assert captured["username"] == "x-bitbucket-api-token-auth"
    assert captured["token"] == "s3cret-value"
    assert "s3cret-value" not in output


def test_a_github_address_is_cloned_with_its_own_username(
    monkeypatch, tmp_path
):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "s3cret-value")
    captured = {}
    monkeypatch.setattr(git, "clone", _fake_clone(captured))
    monkeypatch.setattr(git, "branch_of", lambda destination, runner=None: "master")

    exit_code = main(
        [
            "repo-clone",
            "--repo",
            "https://github.com/octocat/Hello-World",
            "--destination",
            str(tmp_path / "checkout"),
        ]
    )

    assert exit_code == 0
    assert captured["username"] == "x-access-token"
    assert captured["token"] == "s3cret-value"


def test_a_failed_clone_reports_the_reason(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("BITBUCKET_APP_PASSWORD", "s3cret-value")

    def failing_clone(url, branch, destination, username="", token="", **kwargs):
        return subprocess.CompletedProcess(
            ["git"], 128, "", "fatal: repository not found\n"
        )

    monkeypatch.setattr(git, "clone", failing_clone)

    exit_code = main(
        [
            "repo-clone",
            "--repo",
            "https://bitbucket.org/oumacavin/deployment-workspace",
            "--destination",
            str(tmp_path / "workspace"),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "the clone of" in captured.err
    assert "repository not found" in captured.err


def test_the_checkout_is_prepared_for_a_later_push(tmp_path):
    """The push has to authenticate, and the credential stays off the disk."""
    destination = tmp_path / "workspace"
    destination.mkdir()
    subprocess.run(["git", "init", "-q", str(destination)], check=True)

    cli._configure_push_credential(
        destination, "x-bitbucket-api-token-auth", "bitbucket"
    )

    stored = subprocess.run(
        ["git", "-C", str(destination), "config", "--get", "credential.helper"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert "BITBUCKET_APP_PASSWORD" in stored
    assert "x-bitbucket-api-token-auth" in stored

    environment = dict(os.environ)
    environment["BITBUCKET_APP_PASSWORD"] = "s3cret-value"

    # Git reads the helper the way it reads it in the field: the leading
    # exclamation mark marks a shell snippet and git appends the operation.
    printed = subprocess.run(
        ["git", "-c", f"credential.helper={stored}", "credential", "fill"],
        input="protocol=https\nhost=bitbucket.org\n\n",
        capture_output=True,
        text=True,
        env=environment,
    ).stdout
    assert "username=x-bitbucket-api-token-auth" in printed
    assert "password=s3cret-value" in printed
