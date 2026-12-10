"""Failure classification for deployed workloads.

Classification is rule based and deterministic: pod state, container exit
codes and cluster events decide the signature. A language model may add a
plain-language summary of the logs, but it never selects the remediation.
"""

from __future__ import annotations

import hashlib
import re
from typing import Sequence

from .models import Finding, RemediationAction

_OOM_EXIT_CODES = {137}
_IMAGE_PULL_HINTS = ("imagepullbackoff", "errimagepull", "failed to pull image", "pull access denied")
_CRASH_HINTS = ("crashloopbackoff", "back-off restarting failed container")

# The module the application requires and the image does not carry. The
# change is in the repository, so no change on the cluster can fix it.
_MISSING_MODULE_HINTS = (
    "cannot find module",
    "modulenotfound",
    "no module named",
    "cannot load module",
)

# The name of the module in the message of the runtime.
_MODULE_NAME = re.compile(
    r"cannot find module ['\"]([^'\"]+)['\"]"
    r"|ModuleNotFoundError: ([\w@/.:-]+)"
    r"|no module named ([A-Za-z_][\w.]*)",
    re.IGNORECASE,
)


def _first_matching_line(text: str, hints: Sequence[str]) -> str:
    """Return the first line that holds one of the hints."""
    for line in (text or "").splitlines():
        lowered = line.lower()
        if any(hint in lowered for hint in hints):
            return line.strip()
    return ""


def _module_name(text: str) -> str:
    """Return the name of the module the runtime could not find."""
    match = _MODULE_NAME.search(text or "")
    if not match:
        return ""
    return next((group for group in match.groups() if group), "")


def _finding_id(signature: str, detail: str) -> str:
    digest = hashlib.sha1(f"{signature}:{detail}".encode("utf-8")).hexdigest()[:10]
    return f"{signature}-{digest}"


def finding_id(signature: str, detail: str) -> str:
    """Return the identifier of a finding.

    The identifier is derived from the signature and the detail, so the
    same failure carries the same identifier in every run.
    """
    return _finding_id(signature, detail)


def classify(
    states: Sequence[dict],
    events: Sequence[str],
    logs: Sequence[str] = (),
) -> list[Finding]:
    """Turn cluster signals into findings."""
    findings: list[Finding] = []
    evidence = [str(event) for event in events]
    log_text = "\n".join(str(entry) for entry in logs)
    haystack = (log_text + "\n" + "\n".join(evidence)).lower()

    if any(hint in haystack for hint in _IMAGE_PULL_HINTS):
        findings.append(
            Finding(
                id=_finding_id("image_pull_failure", "cluster"),
                signature="image_pull_failure",
                severity="error",
                summary=(
                    "The kubelet cannot pull the container image. The image reference, "
                    "the registry credentials or the image pull secret are the usual cause."
                ),
                evidence=evidence[:6],
                proposed_actions=["recreate_pull_secret", "rollout_undo"],
            )
        )

    missing = _first_matching_line(log_text, _MISSING_MODULE_HINTS)
    if missing:
        # The image is missing a module the source requires. The pods are
        # restarted with the same image, so a change on the cluster would
        # only repeat the failure.
        module = _module_name(log_text)
        subject = f"the module {module}" if module else "a module"
        evidence = [missing]
        for state in states[:1]:
            evidence.append(f"restarts: {int(state.get('restarts') or 0)}")
            evidence.append(f"exit code: {state.get('last_exit_code')}")
        findings.append(
            Finding(
                id=_finding_id("missing_module", missing),
                signature="missing_module",
                severity="error",
                summary=(
                    f"The application requires {subject}, and the image does not"
                    " carry it. The change is in the repository: declare the"
                    " module in the manifest and build the image again. No"
                    " change on the cluster can fix it, so the agent proposes"
                    " none."
                ),
                evidence=evidence,
                proposed_actions=[],
                fix_scope="repository",
            )
        )

    for state in states:
        reason = str(state.get("last_reason") or "")
        phase = str(state.get("phase") or "")
        exit_code = state.get("last_exit_code")
        restarts = int(state.get("restarts") or 0)
        name = str(state.get("name") or "")

        if reason == "OOMKilled" or exit_code in _OOM_EXIT_CODES:
            findings.append(
                Finding(
                    id=_finding_id("out_of_memory", name),
                    signature="out_of_memory",
                    severity="error",
                    summary=(
                        f"Container {name} was terminated for exceeding its memory limit. "
                        "The workload is restarted with the same limit, so the loop repeats."
                    ),
                    evidence=[f"last terminated reason: {reason}", f"exit code: {exit_code}"],
                    proposed_actions=["increase_memory_limit", "scale_replicas"],
                )
            )
            continue

        if findings:
            continue

        if any(hint in haystack for hint in _CRASH_HINTS) or (
            phase == "Running" and restarts > 2 and exit_code == 1
        ):
            findings.append(
                Finding(
                    id=_finding_id("container_crash", name),
                    signature="container_crash",
                    severity="error",
                    summary=(
                        f"Container {name} is restarting repeatedly. The previous instance "
                        "terminated with a non-zero exit code."
                    ),
                    evidence=[f"restarts: {restarts}", f"exit code: {exit_code}", *evidence[:4]],
                    proposed_actions=["rollout_undo", "restart_rollout"],
                )
            )
            continue

    if not findings and evidence:
        findings.append(
            Finding(
                id=_finding_id("cluster_warning", ",".join(evidence[:2])),
                signature="cluster_warning",
                severity="warning",
                summary="The cluster reported warnings for this workload.",
                evidence=evidence[:6],
                proposed_actions=["restart_rollout"],
            )
        )

    return findings


def build_actions(
    finding: Finding,
    namespace: str,
    service_name: str,
    deployment_name: str,
) -> list[RemediationAction]:
    """Turn a finding into concrete, allowlisted remediation actions."""
    actions: list[RemediationAction] = []
    if finding.fix_scope == "repository":
        # A cause that lives in the repository is fixed by a commit, and
        # no change on the cluster would fix it. The pods would come back
        # with the same image and the same failure.
        return actions
    for kind in finding.proposed_actions:
        if kind == "rollout_undo":
            command = f"kubectl rollout undo deployment/{deployment_name} -n {namespace}"
            description = f"Roll deployment {deployment_name} back to the previous revision."
            risk = "low"
        elif kind == "restart_rollout":
            command = f"kubectl rollout restart deployment/{deployment_name} -n {namespace}"
            description = f"Restart the pods of deployment {deployment_name}."
            risk = "low"
        elif kind == "scale_replicas":
            command = f"kubectl scale deployment/{deployment_name} --replicas=3 -n {namespace}"
            description = f"Raise the replica count of {deployment_name} to spread load."
            risk = "medium"
        elif kind == "increase_memory_limit":
            command = (
                f"kubectl set resources deployment/{deployment_name} "
                f"--limits=memory=1Gi --requests=memory=512Mi -n {namespace}"
            )
            description = (
                f"Raise the memory limit of {deployment_name} to 1Gi and the"
                " memory request to 512Mi."
            )
            risk = "medium"
        elif kind == "relax_readiness_probe":
            patch = '[{"op":"replace","path":"/spec/template/spec/containers/0/readinessProbe/periodSeconds","value":20}]'
            command = (
                f"kubectl patch deployment/{deployment_name} -n {namespace} "
                f"--type=json -p='{patch}'"
            )
            description = f"Relax the readiness probe of {deployment_name}."
            risk = "medium"
        elif kind == "recreate_pull_secret":
            command = (
                f"kubectl delete secret acr-pull -n {namespace} --ignore-not-found && "
                f"kubectl create secret docker-registry acr-pull -n {namespace} "
                f"--docker-server=<registry> --docker-username=<account> "
                f"--docker-password=<secret> --docker-email=<email>"
            )
            description = (
                f"Recreate the image pull secret in namespace {namespace}. "
                "The credential values are supplied at execution time and never stored."
            )
            risk = "high"
        else:
            continue

        actions.append(
            RemediationAction(
                id=f"{finding.id}-{kind}",
                kind=kind,
                description=description,
                command=command,
                dry_run_diff=f"# {kind}\n{command}",
                risk=risk,  # type: ignore[arg-type]
            )
        )
    return actions


# The ways a stack trace names the place it failed. The extensions are
# the ones of the languages the agent detects, so a port in a URL or a
# timestamp is not read as a place in the code.
_CODE_EXTENSIONS = (
    "py",
    "js",
    "mjs",
    "cjs",
    "jsx",
    "ts",
    "tsx",
    "java",
    "kt",
    "cs",
    "go",
    "rb",
    "php",
    "rs",
)
_CODE_FILE = r"[\w./\\-]+\.(?:" + "|".join(_CODE_EXTENSIONS) + r")"

_CODE_REFERENCE_PATTERNS = (
    # Python: File "/app/main.py", line 42, in handler
    re.compile(r'File "([^"]+)", line (\d+)'),
    # Node: at Object.<anonymous> (/app/server.js:12:9)
    re.compile(r"\((" + _CODE_FILE + r"):(\d+)(?::\d+)?\)"),
    # .NET: in /app/Program.cs:line 21
    re.compile(r"in (" + _CODE_FILE + r"):line (\d+)"),
    # Java and the rest: (Service.java:42)
    re.compile("(" + _CODE_FILE + r"):(\d+)"),
)


def extract_code_references(
    logs: Sequence[str], limit: int = 8
) -> list[tuple[str, int]]:
    """Return the places in the code that the logs name.

    A stack trace carries the file and the line it failed at. Those are
    the origins of a failure, and they are what a developer needs to see
    instead of the whole log.
    """
    found: list[tuple[str, int]] = []
    for entry in logs:
        for line in str(entry).splitlines():
            for pattern in _CODE_REFERENCE_PATTERNS:
                for match in pattern.finditer(line):
                    path = match.group(1)
                    try:
                        number = int(match.group(2))
                    except ValueError:
                        continue
                    if number < 1 or (path, number) in found:
                        continue
                    found.append((path, number))
                    if len(found) >= limit:
                        return found
    return found


def extract_error_lines(logs: Sequence[str], limit: int = 12) -> list[str]:
    """Return the most relevant error lines from container logs."""
    pattern = re.compile(r"(error|exception|fatal|panic|traceback|failed|refused)", re.IGNORECASE)
    selected: list[str] = []
    for entry in logs:
        for line in str(entry).splitlines():
            if pattern.search(line):
                selected.append(line.strip())
            if len(selected) >= limit:
                return selected
    return selected
