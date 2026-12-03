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
}

# A leading environment assignment, for example CGO_ENABLED=0.
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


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
