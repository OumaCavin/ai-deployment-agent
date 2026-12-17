"""Tests for the diagnosis of a rollout that did not finish.

A deployment whose rollout times out leaves pods behind that run and are
not ready. The pods alone do not say so: the rollout of the deployment
carries the truth. The observation has to read it, and it must not call
a half finished rollout a recovery.
"""

from __future__ import annotations

import json
import subprocess

from deploy_agent.diagnosis import classify
from deploy_agent.models import DeploymentJob
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog

from conftest import FakeAzureDevOps, FakeKubernetes

ROLLOUT_HALF = {
    "name": "eduvibe-app",
    "replicas": 2,
    "updated_replicas": 1,
    "ready_replicas": 1,
    "unavailable_replicas": 1,
    "conditions": [
        {
            "type": "Progressing",
            "status": "False",
            "reason": "ProgressDeadlineExceeded",
            "message": 'ReplicaSet "eduvibe-app-7c9f" has timed out progressing.',
        }
    ],
}

ROLLOUT_FINISHED = {
    "name": "eduvibe-app",
    "replicas": 2,
    "updated_replicas": 2,
    "ready_replicas": 2,
    "available_replicas": 2,
    "unavailable_replicas": 0,
    "conditions": [
        {
            "type": "Progressing",
            "status": "True",
            "reason": "NewReplicaSetAvailable",
            "message": "",
        }
    ],
}

PODS_HALF = [
    {"name": "eduvibe-app-1", "phase": "Running", "ready": True, "restarts": 0},
    {
        "name": "eduvibe-app-2",
        "phase": "Running",
        "ready": False,
        "not_ready_reason": "ContainersNotReady: containers with unready status: [eduvibe-app]",
        "restarts": 0,
    },
]


def test_a_pod_that_runs_and_is_not_ready_is_a_finding():
    """The pod runs, so the phase of the pod says nothing about the failure."""
    findings = classify(PODS_HALF, [], [], ROLLOUT_HALF, expected_port=3000)

    assert [finding.signature for finding in findings] == ["pod_not_ready"]
    assert findings[0].severity == "error"
    assert "relax_readiness_probe" in findings[0].proposed_actions


def test_an_unfinished_rollout_is_a_finding():
    """The deployment that did not roll out is not the one that was deployed."""
    findings = classify(
        [{"name": "eduvibe-app-1", "phase": "Running", "ready": True}],
        [],
        [],
        ROLLOUT_HALF,
        expected_port=3000,
    )

    assert [finding.signature for finding in findings] == ["rollout_stalled"]
    assert "restart_rollout" in findings[0].proposed_actions
    assert any("updated: 1" in item for item in findings[0].evidence)
    assert any("unavailable: 1" in item for item in findings[0].evidence)


def test_an_application_that_listens_on_the_loopback_address_is_a_finding_about_the_repository():
    """The kubelet cannot reach a process that listens on 127.0.0.1."""
    findings = classify(
        PODS_HALF,
        [],
        ["Server running on http://127.0.0.1:3000"],
        ROLLOUT_HALF,
        expected_port=3000,
    )

    assert [finding.signature for finding in findings] == ["loopback_listener"]
    assert findings[0].fix_scope == "repository"
    assert findings[0].proposed_actions == []


def test_an_application_that_listens_on_every_interface_is_not_a_loopback_finding():
    """A process that listens on 0.0.0.0 is reachable from the node."""
    findings = classify(
        PODS_HALF,
        [],
        ["Server running on http://0.0.0.0:3000"],
        ROLLOUT_HALF,
        expected_port=3000,
    )

    assert [finding.signature for finding in findings] == ["pod_not_ready"]


def test_the_probe_port_and_the_port_of_the_application_have_to_agree():
    """A probe on a port the application does not serve never passes."""
    findings = classify(
        PODS_HALF,
        [],
        ["listening on port 8081"],
        ROLLOUT_HALF,
        expected_port=3000,
    )

    assert [finding.signature for finding in findings] == ["port_mismatch"]
    assert findings[0].fix_scope == "repository"
    assert "3000" in findings[0].summary
    assert "8081" in findings[0].summary


def test_a_workload_that_rolled_out_names_no_failure():
    """The rules stay quiet when the workload is the one that was deployed."""
    findings = classify(
        [{"name": "eduvibe-app-1", "phase": "Running", "ready": True}],
        [],
        ["listening on port 3000"],
        ROLLOUT_FINISHED,
        expected_port=3000,
    )

    assert findings == []


def test_a_healthy_workload_is_not_judged_by_a_log_it_never_wrote():
    """The cause rules only speak when the cluster shows a problem."""
    findings = classify(
        [{"name": "eduvibe-app-1", "phase": "Running", "ready": True}],
        [],
        ["listening on port 8081"],
        ROLLOUT_FINISHED,
        expected_port=3000,
    )

    assert findings == []


def _agent(settings, tmp_path, states, rollout, logs=None):
    kube = FakeKubernetes(
        states=states,
        log_lines=logs if logs is not None else ["listening on port 3000"],
        rollout=rollout,
    )
    agent = DeploymentAgent(
        settings,
        ado=FakeAzureDevOps(),
        kube=kube,
        audit=AuditLog(path=tmp_path / "audit.log"),
    )
    return agent, kube


def _plan(agent, sample_app):
    from deploy_agent.models import DeploymentRequest, RepositoryRef

    return agent.plan(
        DeploymentRequest(
            repository=RepositoryRef(provider="local", url=str(sample_app), branch="main"),
            service_name="hello-world",
            namespace="apps",
            workspace_repository=RepositoryRef(
                provider="local", url="oumacavin/deployment-workspace", branch="main"
            ),
        )
    )


def test_the_observation_finds_the_stalled_rollout_and_proposes_an_action(
    settings, sample_app, tmp_path
):
    """The reader of the panel gets a finding and something to do about it."""
    agent, _ = _agent(settings, tmp_path, PODS_HALF, ROLLOUT_HALF)
    plan = _plan(agent, sample_app)
    job = agent.execute(plan, "cavin.otieno")
    job.status = "failed"

    agent.observe(job)
    actions = agent.propose_remediation(job)

    assert [finding.signature for finding in job.findings] == ["pod_not_ready"]
    assert actions
    assert all(action.kind in {"relax_readiness_probe", "restart_rollout"} for action in actions)


def test_the_observation_does_not_call_a_stalled_rollout_a_recovery(
    settings, sample_app, tmp_path
):
    """The note tells the truth about a workload that did not recover."""
    agent, _ = _agent(settings, tmp_path, PODS_HALF, {})
    plan = _plan(agent, sample_app)
    job = agent.execute(plan, "cavin.otieno")
    job.status = "failed"

    agent.observe(job)

    note = job.extra.get("observation_note", "")
    assert "recovered on its own" not in note


def test_the_note_reports_the_rollout_that_did_not_finish(settings, sample_app, tmp_path):
    """A reader is told how far the rollout came."""
    agent, _ = _agent(settings, tmp_path, PODS_HALF, {})
    plan = _plan(agent, sample_app)
    job = agent.execute(plan, "cavin.otieno")
    job.status = "failed"
    job.findings = []

    note = agent._observation_note(job, PODS_HALF, [], ROLLOUT_HALF)

    assert "1 of 2 replicas are ready" in note
    assert "recovered on its own" not in note


def test_the_cluster_client_reads_the_rollout_of_the_deployment():
    """The numbers of the rollout come from the cluster."""
    from deploy_agent.config import KubernetesSettings
    from deploy_agent.integrations.kubernetes import KubernetesClient

    payload = json.dumps(
        {
            "metadata": {"name": "eduvibe-app"},
            "spec": {"replicas": 2},
            "status": {
                "updatedReplicas": 1,
                "readyReplicas": 1,
                "availableReplicas": 1,
                "unavailableReplicas": 1,
                "conditions": [
                    {
                        "type": "Progressing",
                        "status": "False",
                        "reason": "ProgressDeadlineExceeded",
                        "message": "timed out progressing",
                    }
                ],
            },
        }
    )

    def runner(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, payload, "")

    client = KubernetesClient(KubernetesSettings(context="kind"), runner=runner)

    state = client.deployment_state("apps", "eduvibe-app")

    assert state["replicas"] == 2
    assert state["updated_replicas"] == 1
    assert state["unavailable_replicas"] == 1
    assert state["conditions"][0]["reason"] == "ProgressDeadlineExceeded"


def test_the_cluster_client_reports_a_pod_that_is_not_ready():
    """The readiness of a pod comes from the cluster, not from the phase."""
    from deploy_agent.config import KubernetesSettings
    from deploy_agent.integrations.kubernetes import KubernetesClient

    payload = json.dumps(
        {
            "items": [
                {
                    "metadata": {"name": "eduvibe-app-2"},
                    "status": {
                        "phase": "Running",
                        "containerStatuses": [{"ready": False, "restartCount": 0}],
                        "conditions": [
                            {
                                "type": "Ready",
                                "status": "False",
                                "reason": "ContainersNotReady",
                                "message": "containers with unready status",
                            }
                        ],
                    },
                }
            ]
        }
    )

    def runner(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, payload, "")

    client = KubernetesClient(KubernetesSettings(context="kind"), runner=runner)

    states = client.pod_states("apps", "app=eduvibe-app")

    assert states[0]["ready"] is False
    assert "ContainersNotReady" in states[0]["not_ready_reason"]


def test_a_job_that_failed_before_the_workload_existed_says_so(settings, sample_app, tmp_path):
    """A job with no pod has nothing to read, and the note says it."""
    agent, _ = _agent(settings, tmp_path, [], {})
    plan = _plan(agent, sample_app)
    job = DeploymentJob(id="job1", plan_id=plan.id, status="failed")
    agent.register_plan(plan)

    note = agent._observation_note(job, [], [], {})

    assert "no pod" in note
    assert "does not run now" in note


def _node_app(folder, server_line):
    """Write a small Node application that binds the given way."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "package.json").write_text(
        json.dumps(
            {
                "name": "hello-world",
                "version": "1.0.0",
                "scripts": {"start": "node server.js"},
                "engines": {"node": "20"},
            }
        ),
        encoding="utf-8",
    )
    (folder / "server.js").write_text(
        "const http = require('http');\n"
        "const app = http.createServer((req, res) => res.end('ok'));\n"
        + server_line
        + "\n",
        encoding="utf-8",
    )
    return folder


def test_the_plan_names_a_loopback_bind_before_the_image_is_built(settings, tmp_path):
    """A process that binds the loopback address is named before the build."""
    from deploy_agent.models import DeploymentRequest, RepositoryRef

    folder = _node_app(tmp_path / "loopback", "app.listen(3000, '127.0.0.1');")
    agent = DeploymentAgent(settings, audit=AuditLog(path=tmp_path / "audit.log"))

    plan = agent.plan(
        DeploymentRequest(
            repository=RepositoryRef(provider="local", url=str(folder), branch="main"),
            service_name="hello-world",
            namespace="apps",
        )
    )

    assert any("loopback" in finding for finding in plan.findings)


def test_a_plan_for_an_application_that_listens_on_every_interface_names_no_address(
    settings, tmp_path
):
    """A process that listens on every interface is reachable from the node."""
    from deploy_agent.models import DeploymentRequest, RepositoryRef

    folder = _node_app(tmp_path / "public", "app.listen(3000);")
    agent = DeploymentAgent(settings, audit=AuditLog(path=tmp_path / "audit.log"))

    plan = agent.plan(
        DeploymentRequest(
            repository=RepositoryRef(provider="local", url=str(folder), branch="main"),
            service_name="hello-world",
            namespace="apps",
        )
    )

    assert not any("loopback" in finding for finding in plan.findings)


def test_the_relaxed_probe_gives_the_application_time_to_start():
    """A slow start is the reason a pod never becomes ready."""
    from deploy_agent.diagnosis import build_actions
    from deploy_agent.models import Finding

    finding = Finding(
        id="pod_not_ready-1",
        signature="pod_not_ready",
        severity="error",
        summary="The pods run but are not ready.",
        proposed_actions=["relax_readiness_probe", "restart_rollout"],
    )
    actions = build_actions(finding, "apps", "hello-world", "hello-world")

    relaxed = [action for action in actions if action.kind == "relax_readiness_probe"]
    assert relaxed
    assert "initialDelaySeconds" in relaxed[0].command
    assert "failureThreshold" in relaxed[0].command


def test_the_note_of_a_successful_deployment_says_how_the_two_fit(settings, sample_app, tmp_path):
    """The observation of a healthy workload is tied to the deployment."""
    agent, _ = _agent(settings, tmp_path, [{"name": "api-1", "phase": "Running", "ready": True}], ROLLOUT_FINISHED)
    plan = _plan(agent, sample_app)
    job = agent.execute(plan, "cavin.otieno")
    job.status = "deployed"

    agent.observe(job)

    note = job.extra.get("observation_note", "")
    assert "The deployment succeeded" in note
    assert "2 of 2 replicas are ready" in note


def test_the_note_of_a_successful_deployment_without_a_rollout(settings, sample_app, tmp_path):
    """A workload outside a cluster has no rollout to report."""
    agent, _ = _agent(settings, tmp_path, [{"name": "api-1", "phase": "Running", "ready": True}], {})
    plan = _plan(agent, sample_app)
    job = agent.execute(plan, "cavin.otieno")
    job.status = "deployed"

    agent.observe(job)

    note = job.extra.get("observation_note", "")
    assert "The deployment succeeded, and the workload runs now." in note
