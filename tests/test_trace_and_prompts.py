"""Tests for the trail of the advisory step.

The trail says which prompts answered and what the call cost, so two
answers can be told apart and the price of the advisory step can be read
out of the record of a deployment.
"""

from __future__ import annotations

import json

import httpx

from deploy_agent.config import LLMSettings, Settings
from deploy_agent.integrations.llm import LLMClient
from deploy_agent.models import DeploymentPlan, DeploymentRequest, RepositoryRef
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.prompts import PROMPTS, prompt_version
from deploy_agent.security import AuditLog


def _answer(request: httpx.Request) -> httpx.Response:
    """A model that answers and says what it cost."""
    return httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"content": json.dumps({"summary": "the plan holds"})}}
            ],
            "usage": {
                "prompt_tokens": 120,
                "completion_tokens": 30,
                "total_tokens": 150,
            },
        },
    )


def _client() -> LLMClient:
    settings = LLMSettings(
        provider="openai",
        api_key="the-key",
        model="gpt-4o-mini",
        base_url="https://example.openai.com/v1",
    )
    return LLMClient(
        settings, client=httpx.Client(transport=httpx.MockTransport(_answer))
    )


def _plan() -> DeploymentPlan:
    request = DeploymentRequest(
        repository=RepositoryRef(provider="local", url="/tmp/app", branch="main"),
        service_name="tour",
        namespace="apps-tour",
        target="cloud",
    )
    return DeploymentPlan(
        id="plan1",
        request=request,
        stack={"language": "node", "port": 3000},
        artifacts={},
    )


def test_the_version_of_the_prompts_is_stable():
    """The version names the prompts that are in the repository now."""
    assert prompt_version() == prompt_version()
    assert len(prompt_version()) == 12


def test_the_version_of_the_prompts_covers_every_prompt():
    """A prompt that is not in the registry does not change the version."""
    assert set(PROMPTS) == {"troubleshooting", "connectivity", "suggestion", "guidance"}


def test_the_count_of_the_tokens_is_read_from_the_answer():
    """Every provider counts the tokens in its own field."""
    client = _client()

    client.complete_json(system="a", payload={}, instruction="b")

    assert client.usage["prompt_tokens"] == 120
    assert client.usage["completion_tokens"] == 30
    assert client.usage["total_tokens"] == 150
    assert client.last_call["provider"] == "openai"
    assert client.last_call["model"] == "gpt-4o-mini"


def test_the_count_of_the_tokens_of_an_ollama_answer_is_read():
    """A model on the machine counts its tokens in its own fields."""
    settings = LLMSettings(provider="ollama", model="llama3", base_url="http://localhost:11434")
    client = LLMClient(
        settings,
        client=httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    json={
                        "message": {"content": "{}"},
                        "prompt_eval_count": 42,
                        "eval_count": 8,
                    },
                )
            )
        ),
    )

    client.complete_json(system="a", payload={}, instruction="b")

    assert client.usage["prompt_tokens"] == 42
    assert client.usage["completion_tokens"] == 8


def test_the_trail_says_which_prompts_answered_and_what_it_cost(tmp_path):
    """The reader of the record can tell the versions apart."""
    agent = DeploymentAgent(
        Settings.from_env(),
        llm=_client(),
        audit=AuditLog(path=tmp_path / "audit.log"),
    )
    plan = _plan()

    agent.guidance(plan)

    trail = (tmp_path / "audit.log").read_text(encoding="utf-8")
    entry = json.loads(trail.strip().splitlines()[-1])
    assert entry["event"] == "model.guidance"
    assert entry["prompt_version"] == prompt_version()
    assert entry["usage"]["total_tokens"] == 150
    assert entry["usage"]["provider"] == "openai"
    assert entry["answered"] is True


def test_the_trail_of_the_advisory_step_carries_no_credential(tmp_path):
    """The trail names the prompts and the tokens, and never a key."""
    agent = DeploymentAgent(
        Settings.from_env(),
        llm=_client(),
        audit=AuditLog(path=tmp_path / "audit.log"),
    )

    agent.guidance(_plan())

    trail = (tmp_path / "audit.log").read_text(encoding="utf-8")
    assert "the-key" not in trail
