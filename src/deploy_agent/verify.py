"""Verification of a deployment and of the result the repository reproduces.

A deployment is not finished when the pods are running. It is finished when
the workload answers and when the artifacts that were committed are the
artifacts the agent generates from the repository again. The command checks
both and reports what it found, so the operator does not have to compare the
files by hand.
"""

from __future__ import annotations

import re

from pathlib import Path
from typing import Any

import httpx

from .models import is_generated_path

# The image tag of a plan carries the time of the plan and the first
# characters of its identifier, so it is different on every run. It is the
# identity of a deployment and not part of the result that has to be
# reproduced, so the comparison puts a placeholder in its place.
IMAGE_TAG = re.compile(r"\b\d{14}-[0-9a-f]{6}\b")


class VerificationResult:
    """One check and what it found."""

    def __init__(
        self,
        name: str,
        ok: bool,
        detail: str = "",
        evidence: list[str] | None = None,
    ) -> None:
        self.name = name
        self.ok = ok
        self.detail = detail
        self.evidence = evidence or []

    def as_dict(self) -> dict[str, Any]:
        """Return the result in the shape the portal and the log use."""
        return {
            "name": self.name,
            "ok": self.ok,
            "detail": self.detail,
            "evidence": list(self.evidence),
        }


class VerificationReport:
    """The outcome of every check of one deployment."""

    def __init__(self, checks: list[VerificationResult]) -> None:
        self.checks = checks

    @property
    def ok(self) -> bool:
        """Whether every check passed."""
        return all(check.ok for check in self.checks)

    def as_dict(self) -> dict[str, Any]:
        """Return the report in the shape the portal and the log use."""
        return {
            "ok": self.ok,
            "checks": [check.as_dict() for check in self.checks],
        }


def normalise(text: str) -> str:
    """Put a placeholder in the place of the image tag."""
    return IMAGE_TAG.sub("<image-tag>", text or "")


def conformance_findings(plan: Any) -> list[str]:
    """Run the checks of the platform over the artifacts of a plan."""
    from .validation import (
        check_container_user,
        check_dockerfile,
        check_pipeline,
        check_secrets,
    )

    artifacts = plan.artifacts
    findings: list[str] = []
    findings.extend(check_dockerfile(artifacts.dockerfile))
    findings.extend(check_container_user(artifacts.dockerfile))
    if artifacts.pipeline_yaml:
        findings.extend(check_pipeline(artifacts.pipeline_yaml))
    findings.extend(check_secrets(artifacts.as_file_map()))
    return findings


def compare_artifacts(expected: dict[str, str], actual: dict[str, str]) -> list[str]:
    """Return the files that differ, the image tag left out."""
    differences: list[str] = []
    for name in sorted(set(expected) | set(actual)):
        left = expected.get(name)
        right = actual.get(name)
        if left is None:
            differences.append(f"{name} is not in the result")
            continue
        if right is None:
            differences.append(f"{name} was not generated again")
            continue
        if normalise(left) != normalise(right):
            differences.append(f"{name} differs")
    return differences


def published_folder(destination: Path, plan: Any) -> Path:
    """Return the folder of the application in a checkout of the workspace."""
    folder = plan.request.workspace_folder
    return destination / folder if folder else destination


def verify(
    agent: Any,
    plan: Any,
    destination: Path | None = None,
    url: str = "",
    token: str = "",
    timeout: float = 10.0,
) -> VerificationReport:
    """Verify a deployment and report what was found.

    The checks are the ones an operator would otherwise do by hand: the
    artifacts pass the practices of the platform, the repository generates
    the same artifacts again, the committed files are the artifacts of the
    plan and the workload answers.
    """
    checks: list[VerificationResult] = []

    findings = conformance_findings(plan)
    checks.append(
        VerificationResult(
            "the artifacts of the plan pass the conformance checks",
            not findings,
            "no deviation was found"
            if not findings
            else f"{len(findings)} deviation(s) were found",
            findings,
        )
    )

    try:
        again = agent.plan(plan.request, token)
    except Exception as error:  # the reason is reported, not raised
        checks.append(
            VerificationResult(
                "the repository reproduces the plan",
                False,
                f"the plan could not be built again: {error}",
            )
        )
    else:
        differences = compare_artifacts(
            plan.artifacts.as_file_map(), again.artifacts.as_file_map()
        )
        checks.append(
            VerificationResult(
                "the repository reproduces the plan",
                not differences,
                "every artifact is generated again"
                if not differences
                else f"{len(differences)} artifact(s) differ",
                differences,
            )
        )
        same_stack = plan.stack.model_dump() == again.stack.model_dump()
        checks.append(
            VerificationResult(
                "the stack is detected the same way",
                same_stack,
                f"{plan.stack.language} {plan.stack.framework} {plan.stack.runtime_version}"
                if same_stack
                else "the detection of the two runs differs",
                []
                if same_stack
                else [
                    "first: " + str(plan.stack.model_dump()),
                    "again: " + str(again.stack.model_dump()),
                ],
            )
        )
        same_findings = list(plan.findings) == list(again.findings)
        checks.append(
            VerificationResult(
                "the findings of the plan are the same",
                same_findings,
                "the two runs report the same findings"
                if same_findings
                else "the findings of the two runs differ",
                []
                if same_findings
                else [
                    "first: " + str(plan.findings),
                    "again: " + str(again.findings),
                ],
            )
        )

    if destination is not None:
        folder = published_folder(destination, plan)
        differences: list[str] = []
        expected = plan.artifacts.as_file_map()
        for name, content in expected.items():
            path = folder / name
            if not path.exists():
                differences.append(f"{name} is not in {folder}")
            elif path.read_text(encoding="utf-8") != content:
                differences.append(f"{name} in {folder} differs from the plan")
        for path in sorted(folder.rglob("*")):
            if not path.is_file():
                continue
            relative = str(path.relative_to(folder))
            if relative in expected:
                continue
            if is_generated_path(relative):
                # A file of an earlier plan that the new plan does not
                # write would be applied to the cluster next to the
                # artifacts of the plan.
                differences.append(
                    f"{relative} in {folder} is not an artifact of the plan"
                )
        checks.append(
            VerificationResult(
                "the committed files are the artifacts of the plan",
                not differences,
                f"{folder} holds the artifacts of the plan"
                if not differences
                else f"{len(differences)} file(s) differ",
                differences,
            )
        )

    if url:
        checks.append(_probe(url, timeout))

    return VerificationReport(checks)


def _probe(url: str, timeout: float) -> VerificationResult:
    """Ask the workload whether it answers."""
    try:
        response = httpx.get(url, timeout=timeout, follow_redirects=True)
    except Exception as error:
        return VerificationResult(
            "the workload answers",
            False,
            f"{url} did not answer: {type(error).__name__}",
        )
    ok = response.status_code < 400
    body = response.text.strip().replace(chr(10), " ")[:200]
    return VerificationResult(
        "the workload answers",
        ok,
        f"{url} answered with {response.status_code}",
        [body] if body else [],
    )
