"""Tests that the documentation keeps up with the agent.

A README that names a command the agent does not have, or that leaves a
command out, sends a reader the wrong way. The three lists below are read
from the code, so the test fails the day the code moves and the text
does not.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
RUNBOOK = (ROOT / "docs/RUNBOOK.md").read_text(encoding="utf-8")
ENVIRONMENT = (ROOT / ".env.example").read_text(encoding="utf-8")
CLI = (ROOT / "src/deploy_agent/cli.py").read_text(encoding="utf-8")
API = (ROOT / "src/deploy_agent/api.py").read_text(encoding="utf-8")
CONFIG = (ROOT / "src/deploy_agent/config.py").read_text(encoding="utf-8")


def commands() -> list[str]:
    """Return the commands the agent answers to."""
    return sorted(set(re.findall(r'sub\.add_parser\(\s*"([a-z0-9-]+)"', CLI)))


def endpoints() -> list[str]:
    """Return the calls the portal answers to."""
    return sorted(
        {path for _, path in re.findall(r'@app\.(get|post)\("([^"]+)"', API)}
    )


def configuration_keys() -> list[str]:
    """Return the values the agent reads from the environment."""
    block = CONFIG.split("CONFIGURATION_KEYS = (")[1].split(")")[0]
    return sorted(set(re.findall(r'"([A-Z][A-Z0-9_]+)"', block)))


def test_the_readme_names_every_command():
    """A reader finds the command in the README."""
    missing = [name for name in commands() if name not in README]
    assert missing == [], "commands missing from the README: " + ", ".join(missing)


def test_the_readme_names_every_call_of_the_portal():
    """A reader finds the call in the README."""
    missing = [path for path in endpoints() if path not in README]
    assert missing == [], "calls missing from the README: " + ", ".join(missing)


def test_every_value_of_the_environment_is_documented():
    """A reader finds every value the agent reads in one of the three files."""
    missing = [
        key
        for key in configuration_keys()
        if key not in README and key not in RUNBOOK and key not in ENVIRONMENT
    ]
    assert missing == [], "values missing from the documentation: " + ", ".join(missing)


def test_the_readme_shows_the_identity_of_the_workload():
    """The step that creates the identity of the workload is documented."""
    assert "deploy-agent azure-identity" in README
    assert "azure-identity" in RUNBOOK
    assert "AZURE_CLIENT_SECRET" in README
    assert "AZURE_CLIENT_SECRET" in ENVIRONMENT
