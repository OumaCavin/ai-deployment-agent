"""Tests for the git access of the agent.

The credential travels through the environment, and the branch of a checkout
is read from the checkout itself, so a clone that follows the default branch
of the remote still reports which branch it landed on.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from deploy_agent.integrations import git


def test_the_branch_of_a_checkout_is_read_from_the_checkout():
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        return subprocess.CompletedProcess(command, 0, "master\n", "")

    branch = git.branch_of(Path("/tmp/checkout"), runner=fake_run)

    assert branch == "master"
    assert captured["command"][:2] == ["git", "-C"]


def test_a_checkout_without_a_branch_reports_nothing():
    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, "HEAD\n", "")

    assert git.branch_of(Path("/tmp/checkout"), runner=fake_run) == ""


def test_a_clone_that_names_no_branch_follows_the_remote():
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        return subprocess.CompletedProcess(command, 0, "", "")

    git.clone(
        "https://github.com/octocat/Hello-World.git",
        "",
        Path("/tmp/clone"),
        runner=fake_run,
    )

    assert "--branch" not in captured["command"]
