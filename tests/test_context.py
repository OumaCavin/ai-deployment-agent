"""Tests for the choice of the kubeconfig context."""

from __future__ import annotations

from deploy_agent.cli import _resolve_context
from deploy_agent.config import KubernetesSettings, Settings


class FakeKubernetes:
    """Reports the contexts of a kubeconfig."""

    def __init__(self, settings=None, runner=None) -> None:
        self.available = ["kind-deploy-agent", "kind-other"]
        self.current = "kind-deploy-agent"

    def contexts(self) -> list[str]:
        return list(self.available)

    def current_context(self) -> str:
        return self.current


class FakeAgent:
    def __init__(self, kubernetes) -> None:
        self.kubernetes = kubernetes


def test_an_explicit_context_wins():
    agent = FakeAgent(FakeKubernetes())
    settings = Settings()

    assert _resolve_context(agent, settings, "kind-other") == "kind-other"


def test_a_configured_context_is_used_when_the_kubeconfig_holds_it():
    agent = FakeAgent(FakeKubernetes())
    settings = Settings(kubernetes=KubernetesSettings(context="kind-other"))

    assert _resolve_context(agent, settings) == "kind-other"


def test_a_configured_context_that_does_not_exist_falls_back():
    agent = FakeAgent(FakeKubernetes())
    settings = Settings(kubernetes=KubernetesSettings(context="your-context"))

    assert _resolve_context(agent, settings) == "kind-deploy-agent"


def test_without_a_configured_context_the_current_one_is_used():
    agent = FakeAgent(FakeKubernetes())
    settings = Settings()

    assert _resolve_context(agent, settings) == "kind-deploy-agent"
