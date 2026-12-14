"""The environment of a branch.

A branch of the repository can hold an environment of its own: its own
namespace, its own address and its own image. The production environment
stays untouched while the branch is tested, and the approval of the
change stays separate from the approval of the deployment.
"""

from __future__ import annotations

import re

# A namespace accepts at most 63 characters, and a host label is short,
# so the name of an environment is cut to a length both accept.
MAX_LABEL = 40
MAX_NAMESPACE = 63


def environment_slug(branch: str) -> str:
    """Return the name of the environment of a branch.

    The name is used in a namespace and in a host, so it holds only
    letters, digits and dashes.
    """
    cleaned = re.sub(r"[^a-z0-9-]+", "-", (branch or "").strip().lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    return cleaned[:MAX_LABEL].strip("-") or "branch"


def environment_namespace(service: str, branch: str) -> str:
    """Return the namespace that holds the environment of a branch."""
    base = (service or "app").strip().lower() + "-" + environment_slug(branch)
    cleaned = re.sub(r"[^a-z0-9-]+", "-", base).strip("-")
    return cleaned[:MAX_NAMESPACE].strip("-")


def environment_host(service: str, branch: str, host: str) -> str:
    """Return the address of the environment of a branch.

    The address of the production environment is left alone when the
    plan names none.
    """
    if not host:
        return ""
    name, separator, domain = host.partition(".")
    if not separator:
        return host
    label = re.sub(r"[^a-z0-9-]+", "-", name.strip().lower()).strip("-")
    if not label:
        return host
    return label + "-" + environment_slug(branch) + "." + domain


def environment_pipeline_name(service: str, branch: str) -> str:
    """Return the name of the pipeline of the environment of a branch."""
    base = (service or "app").strip().lower() + "-" + environment_slug(branch)
    cleaned = re.sub(r"[^a-z0-9-]+", "-", base).strip("-")
    return ("deploy-" + cleaned)[:80].strip("-")
