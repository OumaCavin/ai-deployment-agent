"""The history of the deployments of the agent.

A deployment is written to the ledger when it changes, so the portal and
the command line show what happened even after the process that ran it
is gone. The ledger is append-only: a row is added, never rewritten.
The row carries the state of the workload and the inputs of the plan,
and no value of the application and no credential, so it can be written
to disk and shown in a browser.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .models import DeploymentRecord

# A finding that repeats is a problem of the service and not of one run.
ISSUE_REPEAT_THRESHOLD = 2


class DeploymentLedger:
    """The deployments of the agent, kept on disk."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path).expanduser()

    def record(self, record: DeploymentRecord) -> DeploymentRecord:
        """Append one deployment to the ledger."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record.model_dump(), sort_keys=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        return record

    def entries(self) -> list[DeploymentRecord]:
        """Return every deployment, the newest state of each one first."""
        if not self.path.is_file():
            return []
        latest: dict[str, DeploymentRecord] = {}
        order: list[str] = []
        text = self.path.read_text(encoding="utf-8")
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = DeploymentRecord.model_validate(json.loads(line))
            except (ValueError, json.JSONDecodeError):
                # A line that is not a deployment is skipped: the ledger
                # is written by the agent and read by the agent.
                continue
            if record.id not in latest:
                order.append(record.id)
            latest[record.id] = record
        records = [latest[key] for key in order]
        records.sort(key=lambda item: item.created_at, reverse=True)
        return records

    def list(
        self,
        service: str = "",
        target: str = "",
        status: str = "",
        limit: int = 0,
    ) -> list[DeploymentRecord]:
        """Return the deployments that match the filters."""
        records = self.entries()
        if service:
            records = [item for item in records if item.service == service]
        if target:
            records = [item for item in records if item.target == target]
        if status:
            records = [item for item in records if item.status == status]
        if limit and limit > 0:
            records = records[:limit]
        return records

    def get(self, deployment_id: str) -> DeploymentRecord | None:
        """Return one deployment, or nothing when it is unknown."""
        for record in self.entries():
            if record.id == deployment_id:
                return record
        return None

    def services(self) -> list[dict[str, Any]]:
        """Return one entry per service, with its deployments and its issues."""
        grouped: dict[str, list[DeploymentRecord]] = {}
        for record in self.entries():
            grouped.setdefault(record.service or "(unnamed)", []).append(record)
        result = []
        for service, records in grouped.items():
            environments = sorted({item.environment for item in records if item.environment})
            result.append(
                {
                    "service": service,
                    "deployments": len(records),
                    "status": records[0].status,
                    "live_url": records[0].live_url,
                    "live_url_verified": records[0].live_url_verified,
                    "updated_at": records[0].updated_at,
                    "environments": environments,
                    "issues": group_issues(records),
                }
            )
        result.sort(key=lambda item: item["service"])
        return result


def group_issues(records: Iterable[DeploymentRecord]) -> list[dict[str, Any]]:
    """Group the findings of the deployments of one service.

    A finding that repeats across deployments is a problem of the
    service, so the group says how often it was seen and whether it is
    repeated.
    """
    grouped: dict[str, dict[str, Any]] = {}
    for record in records:
        for finding in record.findings:
            signature = str(finding.get("signature") or finding.get("id") or "")
            if not signature:
                continue
            entry = grouped.setdefault(
                signature,
                {
                    "signature": signature,
                    "summary": str(finding.get("summary") or ""),
                    "severity": str(finding.get("severity") or "error"),
                    "fix_scope": str(finding.get("fix_scope") or "cluster"),
                    "count": 0,
                    "deployments": [],
                    "last_seen": record.updated_at,
                },
            )
            entry["count"] += 1
            if record.id not in entry["deployments"]:
                entry["deployments"].append(record.id)
            summary = str(finding.get("summary") or "")
            if summary:
                entry["summary"] = summary
            if record.updated_at > entry["last_seen"]:
                entry["last_seen"] = record.updated_at
    issues = []
    for entry in grouped.values():
        entry["repeated"] = entry["count"] >= ISSUE_REPEAT_THRESHOLD
        entry["recommendation"] = (
            "the finding was seen in "
            + str(entry["count"])
            + " deployments of the service, so it is fixed once for the service"
            if entry["repeated"]
            else "the finding was seen once, so the next deployment tells whether it repeats"
        )
        issues.append(entry)
    issues.sort(key=lambda item: (-item["count"], item["signature"]))
    return issues
