"""Tests for the states of a deployment and for the filter of the history.

The filter of the history offers the states the agent writes, and the
agent writes one of them while the deployment is under way, so a reader
who looks for a running deployment finds it. The observation says how it
fits the outcome of the deployment, so a failure above and a quiet
observation below are not read as a contradiction.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from deploy_agent.config import Settings
from deploy_agent.models import DEPLOYMENT_STATES, DeploymentJob
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog

from test_local_loop import FakeKubernetes, _plan, _successful_steps

PAGE = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "deploy_agent"
    / "portal"
    / "index.html"
)


def _options() -> list[tuple[str, str]]:
    """Return the states the filter of the page offers."""
    text = PAGE.read_text(encoding="utf-8")
    block = re.search(
        r'<select[^>]*id="deployment-status"[^>]*>(.*?)</select>', text, re.DOTALL
    )
    assert block, "the page has no filter of the state"
    options = []
    for value, label in re.findall(
        r'<option value="([^"]*)">([^<]*)</option>', block.group(1)
    ):
        if value:
            options.append((value, label))
    return options


def test_the_filter_offers_the_states_the_agent_writes():
    """The filter and the agent speak of the same states."""
    assert _options() == [tuple(entry) for entry in DEPLOYMENT_STATES]


def test_every_state_is_a_state_a_job_can_hold():
    """The type of the job holds every state of the list."""
    for value, _ in DEPLOYMENT_STATES:
        job = DeploymentJob(id="job1", plan_id="plan1", status=value)
        assert job.status == value


def test_the_api_publishes_the_states(tmp_path):
    """The portal learns the states from the agent."""
    from fastapi.testclient import TestClient

    from deploy_agent.api import create_app

    app = create_app(Settings.from_env())
    client = TestClient(app)

    answer = client.get("/api/settings")

    assert answer.status_code == 200
    states = answer.json()["deployment_states"]
    assert [(entry["value"], entry["label"]) for entry in states] == list(
        DEPLOYMENT_STATES
    )


def test_the_portal_builds_the_filter_from_the_agent(tmp_path):
    """The options of the page come from the agent, not from the page."""
    from portal_harness import run_portal

    try:
        output = run_portal(
            tmp_path,
            """
        globalThis.responses["/api/settings"] = {
          body: {
            deployment_states: [
              { value: "planned", label: "planned" },
              { value: "running", label: "running" },
            ],
          },
        };
        await portal.loadSettings();
        const select = globalThis.elements["deployment-status"];
        const options = select.children.map(function (option) {
          return option.value + "=" + option.textContent;
        });
        console.log(JSON.stringify({
          options: options,
          label: portal.statusLabel("running"),
        }));
        """,
        )
    except RuntimeError:
        pytest.skip("node is not installed")

    report = json.loads(output)
    assert report["options"] == ["=every state", "planned=planned", "running=running"]
    assert report["label"] == "running"


def test_the_panel_says_what_it_looked_for(tmp_path):
    """A filter that matches nothing says what it looked for."""
    from portal_harness import run_portal

    try:
        output = run_portal(
            tmp_path,
            """
        globalThis.responses["/api/settings"] = {
          body: {
            deployment_states: [
              { value: "running", label: "running" },
              { value: "failed", label: "failed" },
            ],
          },
        };
        await portal.loadSettings();
        const select = globalThis.elements["deployment-status"];
        select.value = "failed";
        globalThis.responses["/api/deployments?status=failed"] = { body: { deployments: [] } };
        await portal.loadDeployments();
        const list = globalThis.elements["deployments-list"];
        console.log(JSON.stringify({ text: list.textContent }));
        """,
        )
    except RuntimeError:
        pytest.skip("node is not installed")

    report = json.loads(output)
    assert "no deployment matches" in report["text"]
    assert "the state failed" in report["text"]


def test_the_deployment_is_in_the_history_while_it_runs(monkeypatch, tmp_path, capsys):
    """The history shows the deployment under way, and not only its end."""
    from deploy_agent.cli import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    capsys.readouterr()

    main(
        [
            "local-deploy",
            "--plan",
            plan_path,
            "--output",
            str(tmp_path / "job.json"),
        ]
    )
    capsys.readouterr()

    ledger = Path(os.environ["DEPLOY_AGENT_DEPLOYMENT_LEDGER"])
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    states = [row["status"] for row in rows]
    assert "running" in states, states
    assert states[-1] == "deployed", states


def test_the_observation_says_how_it_fits_the_deployment(tmp_path):
    """A failure above and a quiet observation below are not a contradiction."""
    kube = FakeKubernetes()
    kube.states = [{"name": "pod-1", "phase": "Running"}]
    agent = DeploymentAgent(
        Settings.from_env(),
        kube=kube,
        audit=AuditLog(path=tmp_path / "audit.log"),
    )
    plan = agent.plan(
        _request(tmp_path),
    )
    agent.register_plan(plan)
    job = DeploymentJob(
        id="job1",
        plan_id=plan.id,
        status="failed",
        extra={"target": "local"},
    )

    agent.observe(job)

    note = job.extra["observation_note"]
    assert "no failure" in note
    assert "recovered on its own" in note


def test_every_state_of_the_filter_reaches_the_history(settings, sample_app, tmp_path):
    """The filter reads the ledger, so every state it offers is in it.

    The pipeline runs while the build is under way, and a deployment
    that was repaired is remediated. Both states are written by the
    agent, so both can be found in the history.
    """
    from conftest import FakeAzureDevOps, FakeKubernetes
    from test_orchestrator import _request as cloud_request

    agent = DeploymentAgent(
        settings,
        ado=FakeAzureDevOps(),
        kube=FakeKubernetes(
            states=[
                {
                    "name": "api-1",
                    "phase": "Running",
                    "restarts": 5,
                    "last_exit_code": 137,
                    "last_reason": "OOMKilled",
                }
            ]
        ),
        audit=AuditLog(path=tmp_path / "audit.log"),
    )
    plan = agent.plan(cloud_request(sample_app))
    job = agent.execute(plan, "cavin.otieno")

    assert "pipeline_created" in _ledger_states()

    agent.observe(job)
    actions = agent.propose_remediation(job)
    agent.remediate(job, actions[0].id, "cavin.otieno")

    assert _ledger_states()[-1] == "remediated"


def _ledger_states() -> list[str]:
    """Return the states the ledger holds, in the order they were written."""
    ledger = Path(os.environ["DEPLOY_AGENT_DEPLOYMENT_LEDGER"])
    if not ledger.is_file():
        return []
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    return [row["status"] for row in rows]


def _request(folder: Path):
    from deploy_agent.models import DeploymentRequest, RepositoryRef

    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(folder), branch="main"),
        service_name="hello-world",
        namespace="apps",
        target="local",
    )
