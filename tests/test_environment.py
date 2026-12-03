"""Tests for the environment the agent hands to a child process.

A placeholder that reaches kubectl is worse than a missing value: kubectl
that cannot read a kubeconfig falls back to a cluster that is not there.
"""

from __future__ import annotations

import os

from deploy_agent.envfile import load_env_file, sanitize_environment


def test_the_example_values_are_not_exported(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "KUBECONFIG=/path/to/kubeconfig\n"
        "KUBECONFIG_CONTEXT=your-context\n"
        "BITBUCKET_APP_PASSWORD=ATATT-real-token\n",
        encoding="utf-8",
    )
    for name in ("KUBECONFIG", "KUBECONFIG_CONTEXT", "BITBUCKET_APP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)

    applied = load_env_file(env_file)

    assert "KUBECONFIG" not in applied
    assert "KUBECONFIG_CONTEXT" not in applied
    assert applied["BITBUCKET_APP_PASSWORD"] == "ATATT-real-token"
    assert "KUBECONFIG" not in os.environ
    assert "KUBECONFIG_CONTEXT" not in os.environ


def test_an_inherited_placeholder_is_removed_from_the_environment(monkeypatch):
    monkeypatch.setenv("KUBECONFIG", "/path/to/kubeconfig")
    monkeypatch.setenv("KUBECONFIG_CONTEXT", "your-context")
    monkeypatch.setenv("BITBUCKET_APP_PASSWORD", "ATATT-real-token")

    removed = sanitize_environment()

    assert sorted(removed) == ["KUBECONFIG", "KUBECONFIG_CONTEXT"]
    assert "KUBECONFIG" not in os.environ
    assert "KUBECONFIG_CONTEXT" not in os.environ
    assert os.environ["BITBUCKET_APP_PASSWORD"] == "ATATT-real-token"


def test_a_real_value_survives_the_sanitising(monkeypatch):
    monkeypatch.setenv("KUBECONFIG", "/home/cavin/.kube/config")
    monkeypatch.setenv("AZURE_DEVOPS_ORG", "my-org")

    removed = sanitize_environment()

    assert removed == []
    assert os.environ["KUBECONFIG"] == "/home/cavin/.kube/config"
    assert os.environ["AZURE_DEVOPS_ORG"] == "my-org"
