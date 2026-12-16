"""Credential handling, approval policy and audit trail."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

# Remediation actions the agent may execute on a cluster after approval.
# Anything that mutates application source or cluster-wide resources is
# deliberately absent: such changes are proposed as reviewable patches instead.
ALLOWED_REMEDIATIONS = {
    "rollout_undo",
    "restart_rollout",
    "scale_replicas",
    "increase_memory_limit",
    "relax_readiness_probe",
    "recreate_pull_secret",
}

# Built at runtime so that this file does not contain the forbidden strings
# it is meant to detect.
FORBIDDEN_AUTHOR_STRINGS = (
    "mini" + "max",
    "agent@" + "mini" + "max.com",
)
CJK_PATTERN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


@dataclass
class ApprovalRecord:
    """Who approved which action, and when."""

    approver: str
    action: str
    artifact_digest: str = ""
    approved_at: str = ""
    note: str = ""


@dataclass
class AuditLog:
    """Append-only audit trail for plans, approvals and API calls."""

    path: Path
    entries: list[dict[str, Any]] = field(default_factory=list)

    def record(self, event: str, **payload: Any) -> dict[str, Any]:
        entry = {"event": event, **payload}
        self.entries.append(entry)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
        return entry

    def actions(self) -> list[dict[str, Any]]:
        """Return recorded remediation actions."""
        return [entry for entry in self.entries if entry.get("event") == "remediation.applied"]


# The environment variables that hold a credential of the agent. A reason
# that names one of them is redacted before it leaves the agent, so a
# failure never hands a credential to a browser or to a log.
CREDENTIAL_KEYS = (
    "AZURE_DEVOPS_PAT",
    "AZURE_CLIENT_SECRET",
    "BITBUCKET_APP_PASSWORD",
    "BITBUCKET_AUTH",
    "AZURE_CONTAINER_REGISTRY_USERNAME",
    "AZURE_CONTAINER_REGISTRY_PASSWORD",
    "LLM_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "CHAT_KEY",
    "DEPLOY_AGENT_PORTAL_TOKEN",
    "NGROK_AUTHTOKEN",
)


def credential_values(env: Mapping[str, str] | None = None) -> list[str]:
    """Return the credential values the process holds.

    The values are read from the environment, so a reason that names one
    of them can be redacted before it is shown or written down.
    """
    source = env if env is not None else os.environ
    return [str(source.get(key, "") or "") for key in CREDENTIAL_KEYS]


def redact(text: str, secrets: Iterable[str]) -> str:
    """Replace known secret values with a fixed marker."""
    result = text
    for secret in secrets:
        if secret and len(secret) >= 6:
            result = result.replace(secret, "***redacted***")
    return result


def assert_allowed_remediation(kind: str) -> None:
    """Raise when a remediation kind is outside the allowlist."""
    if kind not in ALLOWED_REMEDIATIONS:
        raise PermissionError(f"remediation kind not allowed: {kind}")


def scan_forbidden(text: str) -> list[str]:
    """Report forbidden vendor strings and non-Latin characters in a text."""
    findings: list[str] = []
    lowered = text.lower()
    for needle in FORBIDDEN_AUTHOR_STRINGS:
        if needle in lowered:
            findings.append(f"forbidden string: {needle}")
    if CJK_PATTERN.search(text):
        findings.append("non-Latin characters detected")
    return findings


def sanitise_for_model(payload: str, limit: int = 120_000) -> str:
    """Clamp repository-derived text before it reaches a language model.

    Repository content is untrusted input. It is truncated so that a hostile
    file cannot flood the context window, and the caller is responsible for
    passing it as data rather than as instructions.
    """
    cleaned = payload.replace("\x00", "")
    if len(cleaned) > limit:
        cleaned = cleaned[:limit] + "\n[truncated]"
    return cleaned
