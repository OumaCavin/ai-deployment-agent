"""The predefined prompts of the agent.

The advisory step is the only place where a language model speaks. Its
prompts are part of the reviewed code: a reviewer reads them in the
repository, and the portal shows them, so the behaviour of the agent is
never a surprise.
"""

from __future__ import annotations

from collections.abc import Sequence

from .guidance import DOCUMENTS, system_prompt as guidance_system_prompt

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

# The prompt of the connectivity probe. It carries no repository content and no
# cluster data: it only proves that the endpoint answers.
CONNECTIVITY_SYSTEM = (
    "You are a connectivity probe for a deployment agent. You receive no "
    "repository content and no logs. Say only that the endpoint answered."
)

# The instruction that follows the connectivity prompt.
CONNECTIVITY_INSTRUCTION = 'Reply with {"status": "ok"} and nothing else.'

# The prompt of the guidance step. It carries the rules of the agent,
# which live in the package next to the code that applies them, so the model
# reviews a plan against the same contract the generators write to.
GUIDANCE_SYSTEM = guidance_system_prompt()

# The instruction that follows the guidance prompt.
GUIDANCE_INSTRUCTION = (
    "Review the plan against the rules and answer with three things: what the"
    " plan misses, what would break the deployment, and what to check before"
    " the deployment runs. Name the file and the rule behind every point, and"
    " do not change the classification of a finding."
)

# The prompt of the suggestion step. It carries the open findings and
# the actions the agent may take, and it ranks them. The model never
# writes an action of its own.
SUGGESTION_SYSTEM = (
    "You are the advisor of a zero-touch deployment agent. You are given the"
    " open findings of a deployment and the steps the agent may take. Name the"
    " steps that would fix the problem, the most confident one first. You may"
    " only choose from the steps you are given, you never write a command of"
    " your own, and you never change the classification of a finding."
)

# The instruction that follows the suggestion prompt.
SUGGESTION_INSTRUCTION = (
    "Answer with {\"suggestions\": [{\"action\": \"<the id of one of the given"
    " steps>\", \"confidence\": \"high|medium|low\", \"reason\": \"<one"
    " sentence>\"}]}. Give at most three suggestions, the most confident one"
    " first, and give none when no step of the list would fix the problem."
)

# Every prompt of the agent, with the place that uses it.
PROMPTS = {
    "troubleshooting": {
        "purpose": "explain a failure and name the change that would fix it",
        "system": TROUBLESHOOTING_SYSTEM,
        "instruction": TROUBLESHOOTING_INSTRUCTION,
        "used_by": "deploy_agent.orchestrator:DeploymentAgent._advisory_summary",
    },
    "connectivity": {
        "purpose": "prove that the advisory endpoint answers before a deployment",
        "system": CONNECTIVITY_SYSTEM,
        "instruction": CONNECTIVITY_INSTRUCTION,
        "used_by": "deploy_agent.cli:_model_check",
    },
    "suggestion": {
        "purpose": "rank the steps that would fix the open findings",
        "system": SUGGESTION_SYSTEM,
        "instruction": SUGGESTION_INSTRUCTION,
        "used_by": "deploy_agent.orchestrator:DeploymentAgent.suggestion",
    },
    "guidance": {
        "purpose": "review a plan against the rules of the agent",
        "system": GUIDANCE_SYSTEM,
        "instruction": GUIDANCE_INSTRUCTION,
        "used_by": "deploy_agent.orchestrator:DeploymentAgent.guidance",
        "documents": ", ".join(DOCUMENTS),
    },
}


def as_dict() -> dict[str, dict[str, str]]:
    """Return every prompt of the agent, ready to be shown."""
    return {name: dict(prompt) for name, prompt in PROMPTS.items()}


def prompt_version() -> str:
    """Return the version of the prompts.

    The version is a digest of every prompt of the agent, so a change of
    any prompt changes the version and a reader of a job record can tell
    which prompts produced an answer. The version travels with the
    advisory call in the trail of the agent, and it is the handle a
    rollout of a new prompt is measured against.
    """
    import hashlib

    material = "\n".join(
        name + "\n" + str(prompt.get("system", "")) + "\n" + str(prompt.get("instruction", ""))
        for name, prompt in sorted(PROMPTS.items())
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def extra_instruction(extra: Sequence[str]) -> str:
    """Return the instruction that carries the extra prompts of a deployment.

    The predefined prompts are reviewed code and never change. The
    operator may add an instruction of their own to one deployment, and
    it follows the instruction of the step, so the model reads it in
    every place the model speaks about that deployment.
    """
    lines = [str(text).strip() for text in extra or ()]
    lines = [line for line in lines if line]
    if not lines:
        return ""
    body = "\n".join("- " + line for line in lines)
    return (
        "\n\nThe operator of this deployment adds these instructions. They"
        " apply to this deployment only:"
        "\n" + body
    )
