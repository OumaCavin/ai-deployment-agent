"""The predefined prompts of the agent.

The advisory step is the only place where a language model speaks. Its
prompts are part of the reviewed code: a reviewer reads them in the
repository, and the portal shows them, so the behaviour of the agent is
never a surprise.
"""

from __future__ import annotations

# The prompt that explains a failure to a developer and names the change
# that would fix it.
TROUBLESHOOTING_SYSTEM = (
    "You are a Kubernetes troubleshooting assistant. Explain the failure in plain "
    "language for a developer. Do not propose commands and do not change the "
    "classification of the finding. When the evidence carries the code around the "
    "place the failure starts, name the change in the code that would fix it."
)

# The instruction that follows the system prompt.
TROUBLESHOOTING_INSTRUCTION = "Summarise the likely cause in at most three sentences."

# Every prompt of the agent, with the place that uses it.
PROMPTS = {
    "troubleshooting": {
        "purpose": "explain a failure and name the change that would fix it",
        "system": TROUBLESHOOTING_SYSTEM,
        "instruction": TROUBLESHOOTING_INSTRUCTION,
        "used_by": "deploy_agent.orchestrator:DeploymentAgent._advisory_summary",
    },
}


def as_dict() -> dict[str, dict[str, str]]:
    """Return every prompt of the agent, ready to be shown."""
    return {name: dict(prompt) for name, prompt in PROMPTS.items()}
