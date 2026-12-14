"""Tests for the documentation of the two credentials of the portal.

The portal carries two credentials, and they guard two different doors: the
portal token opens the API of the agent, the repository token reads the
source. The tests keep that distinction in the documentation, so a reader
never has to guess which credential belongs to which side.
"""

from __future__ import annotations

from pathlib import Path

from deploy_agent.api import PlanPayload

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
RUNBOOK = (ROOT / "docs" / "RUNBOOK.md").read_text(encoding="utf-8")
ENVIRONMENT_FILE = (ROOT / ".env.example").read_text(encoding="utf-8")
ARCHITECTURE = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")


def _section(document: str, heading: str) -> str:
    """Return the part of a document that belongs to a heading."""
    start = document.index(heading)
    rest = document[start:]
    end = rest.find(chr(10) + "## ")
    return rest if end == -1 else rest[:end]


def test_the_readme_names_the_two_credentials_together():
    section = _section(README, "## The two tokens of the portal")

    assert "DEPLOY_AGENT_PORTAL_TOKEN" in section
    assert "--token-env" in section
    assert "Repository token field" in section


def test_the_readme_gives_each_credential_its_own_heading():
    section = _section(README, "## The two tokens of the portal")

    assert "### The portal token" in section
    assert "### The repository token" in section


def test_the_runbook_names_the_two_credentials_together():
    section = _section(RUNBOOK, "## The two credentials of the portal")

    assert "DEPLOY_AGENT_PORTAL_TOKEN" in section
    assert "--token-env" in section
    assert "401" in section


def test_the_environment_file_tells_the_two_credentials_apart():
    assert "DEPLOY_AGENT_PORTAL_TOKEN=" in ENVIRONMENT_FILE
    assert "It is not the credential of the" in ENVIRONMENT_FILE


def test_the_architecture_draws_the_two_boundaries():
    assert "portal-credentials.mmd" in ARCHITECTURE
    assert "portal-credentials.mmd" in README


def test_the_portal_token_is_a_header_and_the_repository_token_a_field():
    """The portal token never travels in a body: it is a bearer header."""
    assert "repository_token" in PlanPayload.model_fields
    assert "portal_token" not in PlanPayload.model_fields
