"""Checks on the generated artifacts.

A plan is published for review, so a defect in a generated file has to be
reported as a finding. A build agent is an expensive place to discover that a
command in the container file is misspelled.
"""

from __future__ import annotations

import re
import shlex

# The instructions a container file may use.
_DOCKERFILE_INSTRUCTIONS = {
    "FROM",
    "RUN",
    "CMD",
    "LABEL",
    "EXPOSE",
    "ENV",
    "ADD",
    "COPY",
    "ENTRYPOINT",
    "VOLUME",
    "USER",
    "WORKDIR",
    "ARG",
    "ONBUILD",
    "STOPSIGNAL",
    "HEALTHCHECK",
    "SHELL",
}

# The programs the generated files are allowed to run.
_KNOWN_COMMANDS = {
    "npm",
    "yarn",
    "pnpm",
    "pip",
    "pip3",
    "python",
    "python3",
    "mvn",
    "gradle",
    "./gradlew",
    "go",
    "dotnet",
    "sh",
    "chmod",
    "mkdir",
    "cp",
    "echo",
    "apt-get",
    "useradd",
    "groupadd",
    "chown",
    "printf",
}

# A leading environment assignment, for example CGO_ENABLED=0.
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def check_pipeline(text: str) -> list[str]:
    """Report the deviations of a generated pipeline from its expected shape.

    The pipeline is what a build agent runs, so the order of the steps
    is part of the contract: the registry is opened before the image
    is built, and the manifests are applied only after the build
    succeeded. The checkout does not keep the credentials, so a build
    agent never holds a secret it does not need.
    """
    findings: list[str] = []
    body = text or ""
    if "Docker@2" not in body:
        findings.append("the pipeline does not build the image with the Docker task")
    if "KubernetesManifest@1" not in body:
        findings.append(
            "the pipeline does not apply the manifests with the Kubernetes task"
        )
    if "persistCredentials: true" in body:
        findings.append("the pipeline keeps the credentials in the checkout")
    if re.search(r"imageTag:\s*.latest.", body):
        findings.append("the pipeline publishes the image with the tag latest")

    login = body.find("command: login")
    build = body.find("command: buildAndPush")
    if login < 0:
        findings.append("the pipeline does not log in to the registry")
    elif build >= 0 and login > build:
        findings.append("the pipeline builds the image before it logs in to the registry")

    if "dependsOn: Build" not in body:
        findings.append("the deploy stage does not wait for the build stage")
    return findings


def check_container_user(text: str) -> list[str]:
    """Report a container that runs as root.

    A container that runs as root turns an application bug into a
    compromise of the machine, so the generated image names the
    account it runs as.
    """
    users = [
        line.split()[1]
        for line in (text or "").splitlines()
        if line.strip().upper().startswith("USER ") and len(line.split()) > 1
    ]
    if not users:
        return ["the container file does not name the account the container runs as"]
    if any(user.lower() in {"root", "0"} for user in users):
        return ["the container runs as root"]
    return []


# A name the cluster accepts: a lowercase name of letters, digits and
# dashes that starts and ends with a letter or a digit.
_DNS_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def check_kubernetes_name(name: str, what: str) -> list[str]:
    """Report a name the cluster would refuse.

    The API server accepts a lowercase name of letters, digits and
    dashes. A name with an underscore or an upper case letter is refused
    when the manifests are applied, and the refusal arrives as the reason
    of a failed step. It is reported while the plan is written instead.
    """
    if not name:
        return [f"the {what} is required"]
    if not _DNS_LABEL.match(name):
        return [
            f"the {what} '{name}' is not a name Kubernetes accepts: use lowercase"
            " letters, digits and dashes, such as apps or catalog-service"
        ]
    return []


def check_service_name(name: str) -> list[str]:
    """Report a name of a workload that the cluster would refuse.

    The name carries the deployment, the service, the image and the
    selector of the workload, so a name the cluster rejects stops the
    deployment at the worst moment. It is refused while the plan is
    written instead.
    """
    return check_kubernetes_name(name, "name of the workload")


def check_namespace(name: str) -> list[str]:
    """Report a namespace that the cluster would refuse."""
    return check_kubernetes_name(name, "namespace")


def check_secrets(files: dict[str, str]) -> list[str]:
    """Report a credential that reached a generated file.

    The artifacts are published to a repository and are read by every
    reviewer, so a credential in one of them is a leak.
    """
    patterns = (
        ("a bearer token", re.compile(r"(?i)authorization:\s*bearer\s+\S+")),
        (
            "a password",
            re.compile(
                r"(?i)(?<![A-Za-z0-9])"
                r"(password|passwd|secret|api[_-]?key|access[_-]?token)\s*[:=]\s*"
                r"['\"]?[A-Za-z0-9/+_\-]{12,}"
            ),
        ),
        ("a connection string", re.compile(r"(?i)AccountKey=|SharedAccessSignature=")),
    )
    findings: list[str] = []
    for name, text in files.items():
        for label, pattern in patterns:
            if pattern.search(text or ""):
                findings.append(f"{name} carries {label}")
    return findings


def check_dockerfile(text: str) -> list[str]:
    """Report the problems in a generated container file.

    Every instruction has to be one Docker understands, and every command has
    to name a program that exists, so a joined word such as npmprune is
    caught here instead of in a build.
    """
    findings: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        instruction = stripped.split(" ", 1)[0].upper()
        if instruction not in _DOCKERFILE_INSTRUCTIONS:
            findings.append(f"the container file uses an unknown instruction on line {number}")
            continue
        if instruction != "RUN":
            continue
        command = stripped[3:].strip()
        try:
            parts = shlex.split(command)
        except ValueError:
            parts = command.split()
        while parts and _ASSIGNMENT.match(parts[0]):
            parts = parts[1:]
        if not parts:
            findings.append(f"the container file runs an empty command on line {number}")
            continue
        program = parts[0]
        if program not in _KNOWN_COMMANDS:
            findings.append(
                f"the container file runs an unknown command on line {number}: {program}"
            )
    return findings
