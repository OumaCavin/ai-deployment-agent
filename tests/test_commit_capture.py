"""Tests for the commit a deployment carries.

A branch name does not say which code went out, so the agent reads the
commit of the checkout it reads and keeps it in the plan, in the history and
in the row the portal shows.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from deploy_agent.models import DeploymentRequest, RepositoryRef
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog


def _git(root: Path, *arguments: str) -> str:
    """Run a git command in a checkout and return what it printed."""
    result = subprocess.run(
        ["git", "-C", str(root), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )
    return (result.stdout or "").strip()


@pytest.fixture()
def checkout(sample_app: Path) -> Path:
    """A folder that is a git checkout with one commit."""
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    _git(sample_app, "init", "--quiet")
    _git(sample_app, "config", "user.name", "OumaCavin")
    _git(sample_app, "config", "user.email", "cavin.otieno012@gmail.com")
    _git(sample_app, "add", ".")
    _git(sample_app, "commit", "--quiet", "-m", "feat(app): the first commit")
    return sample_app


def _request(root: Path) -> DeploymentRequest:
    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(root), branch="main"),
        service_name="hello-world",
        namespace="apps",
        image_repository="helloworld",
        live_url_host="app.example.com",
    )


def test_the_plan_carries_the_commit_of_the_checkout(settings, checkout, tmp_path):
    """The plan says which commit it was built from."""
    agent = DeploymentAgent(settings, audit=AuditLog(path=tmp_path / "audit.log"))

    plan = agent.plan(_request(checkout))

    assert plan.commit_subject == "feat(app): the first commit"
    assert plan.commit_sha == _git(checkout, "rev-parse", "--short", "HEAD")


def test_a_folder_without_a_checkout_carries_no_commit(settings, sample_app, tmp_path):
    """A folder that is not a checkout holds no commit, and the plan says so."""
    agent = DeploymentAgent(settings, audit=AuditLog(path=tmp_path / "audit.log"))

    plan = agent.plan(_request(sample_app))

    assert plan.commit_sha == ""
    assert plan.commit_subject == ""
