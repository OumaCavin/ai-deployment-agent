"""The values an application reads at startup.

The agent cannot invent a credential and never copies one into an
artifact. It reads the names of the values from the plan, and the
operator supplies them. The values travel from the operator to the
cluster and nowhere else: they are never written into a plan, a job
record, the audit log, the arguments of a process or the output of a
command.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Mapping, Sequence

# The kind of the step that creates the secret. It is not a remediation
# of a broken workload, so it has its own name and its own approval.
CREATE_SECRET = "create_secret"


def read_values_file(path: Path) -> dict[str, str]:
    """Return the values of an environment file.

    The file holds KEY=value lines. A line that starts with a hash is a
    comment, an empty line is ignored, and a line without a sign is not
    a value.
    """
    values: dict[str, str] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        key = key.strip()
        if key:
            values[key] = value.strip().strip('"').strip("'")
    return values


def values_template(
    keys: Sequence[str], service: str = "", namespace: str = ""
) -> str:
    """Return a file the operator fills in with the values of the application.

    The template names the values the application reads and nothing else.
    It holds no value, so it can be handed to whoever fills it in without
    handing out a credential.
    """
    lines = ["# The values the application reads before it serves."]
    if service:
        where = "the service " + service
        if namespace:
            where += " in the namespace " + namespace
        lines.append("# They belong to " + where + ".")
    lines.extend(
        [
            "#",
            "# Fill in every line and hand the file back to the portal, or run:",
            "#   deploy-agent secret-set --plan plan.json \\",
            "#     --values-file values.env --approver <name>",
            "#",
            "# The file holds KEY=value lines. A line that starts with a hash is",
            "# a comment, an empty line is ignored, and a line without a sign is",
            "# not a value. The values reach the cluster as a secret and nowhere",
            "# else.",
            "",
        ]
    )
    lines.extend(f"{key}=" for key in keys)
    return "\n".join(lines) + "\n"


def missing_keys(keys: Sequence[str], values: Mapping[str, str]) -> list[str]:
    """Return the keys the values do not carry."""
    return [key for key in keys if not (values.get(key) or "").strip()]


def write_values_file(values: Mapping[str, str]) -> Path:
    """Write the values to a file only the owner can read.

    The file is the way the values reach kubectl: the name of the file
    travels in the arguments of the process, and the values never do.
    """
    handle, name = tempfile.mkstemp(prefix="deploy-agent-values-")
    path = Path(name)
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        for key, value in values.items():
            stream.write(f"{key}={value}\n")
    os.chmod(path, 0o600)
    return path


def write_manifest_file(content: str) -> Path:
    """Write a rendered manifest to a file only the owner can read."""
    handle, name = tempfile.mkstemp(prefix="deploy-agent-manifest-", suffix=".yaml")
    path = Path(name)
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        stream.write(content)
    os.chmod(path, 0o600)
    return path


def create_arguments(name: str, values_file: Path) -> list[str]:
    """Return the kubectl arguments that render the secret.

    The secret is rendered first and applied afterwards, so a secret that
    is already there is updated instead of refused.
    """
    return [
        "create",
        "secret",
        "generic",
        name,
        f"--from-env-file={values_file}",
        "--dry-run=client",
        "-o",
        "yaml",
    ]
