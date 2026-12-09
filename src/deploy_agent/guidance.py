"""The rules the advisory model reads.

The agent reads a repository, detects the stack, writes a container image,
a CI/CD pipeline and Kubernetes manifests, deploys them and watches the
workload. The artifacts come from the deterministic generators, and the
model never writes one.

The model does read the rules of the craft, so that what it says about a
plan or a failure is the advice a reviewer would give: the same detection,
the same artifact contract, the same checks. The rules live in the package
next to the code that applies them, so a change of the code and a change
of the rules travel together.
"""

from __future__ import annotations

from pathlib import Path

KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"

# The rule documents, in the order the model reads them.
DOCUMENTS = (
    "SKILL.md",
    "stack-detection.md",
    "artifact-rules.md",
    "verification.md",
)


def documents() -> dict[str, str]:
    """Return the rule documents of the agent, keyed by their name.

    A document that is missing is skipped rather than raising, so a
    package that was installed without its data still starts.
    """
    found: dict[str, str] = {}
    for name in DOCUMENTS:
        path = KNOWLEDGE_DIR / name
        if not path.is_file():
            continue
        found[name] = path.read_text(encoding="utf-8")
    return found


def system_prompt() -> str:
    """Return the composed system prompt of the guidance step.

    The prompt carries the rules and nothing else. The data of a request
    travels beside it as untrusted data, so a line of a repository can
    never become an instruction.
    """
    parts = [
        "You are the advisory reviewer of a zero-touch deployment agent.",
        "",
        "The agent reads a repository, detects the stack, writes a container",
        "image, a CI/CD pipeline and Kubernetes manifests, deploys them and",
        "watches the workload. The artifacts are produced by deterministic",
        "generators: you never write one, you never change a finding and you",
        "never touch a cluster. You read the rules of the craft below, and",
        "you say what a reviewer would say: what the plan misses, what would",
        "break the deployment, and what to check before it runs.",
        "",
        "The documents below are the rules of this agent. Your answers follow",
        "them, and you name the rule when you refer to one.",
    ]
    for name, text in documents().items():
        parts.append("")
        parts.append(f'<rules document="{name}">')
        parts.append(text.rstrip())
        parts.append("</rules>")
    return "\n".join(parts)
