"""Tests for the live progress of a deployment.

A deployment runs in the background, so the reader of the portal watches
it while it happens: the phase it is in, how long the phase took, and
what the commands printed. The progress is the record of that, and it
travels with the job.
"""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from deploy_agent.progress import DONE, FAILED, PENDING, RUNNING, Progress
from support import wait_for_job

from test_portal_local import FakeCluster, _plan


def _slow_steps(delay: float = 0.05):
    """Return steps that take their time and that report the progress."""

    def fake_run_steps(steps, runner=None, progress=None):
        transcript = []
        for step in steps:
            if progress is not None:
                progress.start(step.purpose, " ".join(step.command))
                progress.command(" ".join(step.command))
            time.sleep(delay)
            if progress is not None:
                progress.finish(step.purpose, DONE)
            transcript.append(
                {
                    "purpose": step.purpose,
                    "command": " ".join(step.command),
                    "returncode": 0,
                    "output": "ok",
                }
            )
        return transcript, []

    return fake_run_steps


def _failing_steps(reason: str):
    """Return steps that fail in the middle of the first one."""

    def fake_run_steps(steps, runner=None, progress=None):
        step = steps[0]
        if progress is not None:
            progress.start(step.purpose, " ".join(step.command))
        raise RuntimeError(reason)

    return fake_run_steps


# -- the record of the progress -------------------------------------------


def test_the_progress_carries_the_phases_and_the_log():
    """The record says what ran, how long it took and what it printed."""
    progress = Progress()
    progress.note("the deployment starts.")
    progress.add_phase("build the image", "docker build .")
    progress.start("build the image")
    progress.output("Step 1/2 : FROM node:22")
    progress.finish("build the image", DONE)

    record = progress.as_dict()
    phase = record["phases"][0]
    assert phase["name"] == "build the image"
    assert phase["state"] == DONE
    assert phase["duration_ms"] >= 0
    assert phase["clock"]
    assert record["log"][0]["text"] == "the deployment starts."
    assert any("Step 1/2" in entry["text"] for entry in record["log"])
    assert any(
        entry["text"].startswith("Success: build the image")
        for entry in record["log"]
    )


def test_a_phase_that_failed_says_why():
    """A failure is never a bare state: it carries the reason of it."""
    progress = Progress()
    progress.add_phase("apply the manifests")
    progress.start("apply the manifests")
    progress.finish("apply the manifests", FAILED, "the namespace was not found")

    phase = progress.as_dict()["phases"][0]
    assert phase["state"] == FAILED
    assert "the namespace was not found" in phase["detail"]
    assert any(
        "Failure: apply the manifests" in entry["text"]
        for entry in progress.as_dict()["log"]
    )


def test_a_phase_that_never_ran_stays_pending():
    """A phase that was not reached is not a phase that worked."""
    progress = Progress()
    progress.add_phase("wait for the rollout")
    progress.add_phase("read the source")
    progress.start("read the source")
    progress.finish("read the source", DONE)

    states = [phase["state"] for phase in progress.as_dict()["phases"]]
    assert states == [PENDING, DONE]


def test_the_time_of_a_running_phase_grows():
    """A phase that is under way shows how long it has been running."""
    progress = Progress()
    progress.add_phase("build the image")
    progress.start("build the image")

    time.sleep(0.02)
    phase = progress.as_dict()["phases"][0]

    assert phase["state"] == RUNNING
    assert phase["duration_ms"] >= 10


def test_a_deployment_that_stopped_marks_the_phase_it_stopped_in():
    """A phase that never ends is a phase that never worked."""
    progress = Progress()
    progress.add_phase("build the image")
    progress.start("build the image")

    progress.fail_running("the registry refused the image")

    phase = progress.as_dict()["phases"][0]
    assert phase["state"] == FAILED
    assert "the registry refused the image" in phase["detail"]


# -- the progress of a deployment of the portal ---------------------------


def test_the_portal_answers_with_a_deployment_that_runs(
    monkeypatch, tmp_path, sample_app
):
    """The reader watches the deployment, so the job comes back at once."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    monkeypatch.setattr("deploy_agent.local.run_steps", _slow_steps())
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    response = client.post("/api/jobs", json={"approver": "cavin.otieno"})

    assert response.status_code == 200
    job = response.json()
    assert job["status"] == "running"
    progress = job["extra"]["progress"]
    assert progress["state"] == RUNNING
    assert progress["elapsed_ms"] >= 0
    assert progress["log"][0]["text"] == "the deployment starts."

    final = wait_for_job(client, job["id"])
    assert final["status"] == "deployed"
    assert final["extra"]["progress"]["state"] == DONE


def test_the_request_does_not_wait_for_the_deployment(
    monkeypatch, tmp_path, sample_app
):
    """The reader watches the deployment, so the request answers at once."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    monkeypatch.setattr("deploy_agent.local.run_steps", _slow_steps(0.2))
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    start = time.monotonic()
    job = client.post("/api/jobs", json={"approver": "cavin.otieno"}).json()
    elapsed = time.monotonic() - start

    assert elapsed < 1.0, "the request waited for the deployment"
    assert job["status"] == "running"
    wait_for_job(client, job["id"])


def test_the_progress_names_every_phase_of_the_run(
    monkeypatch, tmp_path, sample_app
):
    """The whole of the run is named, so the reader sees what is coming."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    monkeypatch.setattr("deploy_agent.local.run_steps", _slow_steps(0.01))
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    job = client.post("/api/jobs", json={"approver": "cavin.otieno"}).json()
    final = wait_for_job(client, job["id"])

    names = [phase["name"] for phase in final["extra"]["progress"]["phases"]]
    assert "read the source" in names
    assert "build the image" in names
    assert "wait for the rollout" in names
    assert "open the tunnel to the workload" in names
    states = [phase["state"] for phase in final["extra"]["progress"]["phases"]]
    assert set(states) == {DONE}, states


def test_the_phases_of_a_run_are_read_while_it_runs(
    monkeypatch, tmp_path, sample_app
):
    """The progress grows while the deployment works, and it never shrinks."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    monkeypatch.setattr("deploy_agent.local.run_steps", _slow_steps(0.02))
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    job = client.post("/api/jobs", json={"approver": "cavin.otieno"}).json()
    seen: list[int] = []
    for _ in range(400):
        live = client.get(f"/api/jobs/{job['id']}").json()
        progress = live["extra"].get("progress") or {}
        seen.append(len(progress.get("phases") or []))
        if live["status"] not in ("running", "pipeline_created"):
            break
        time.sleep(0.01)

    assert max(seen) > 0
    assert seen == sorted(seen)


def test_a_deployment_that_fails_while_it_runs_is_recorded(
    monkeypatch, tmp_path, sample_app
):
    """A failure under way is a failed deployment, and it says why."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    monkeypatch.setattr(
        "deploy_agent.local.run_steps",
        _failing_steps("the registry refused the image"),
    )
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    response = client.post("/api/jobs", json={"approver": "cavin.otieno"})
    assert response.status_code == 200
    job = wait_for_job(client, response.json()["id"])

    assert job["status"] == "failed"
    assert "the registry refused the image" in " ".join(job["extra"]["failures"])
    states = [
        phase["state"] for phase in job["extra"]["progress"]["phases"]
    ]
    assert FAILED in states
    assert job["extra"]["progress"]["state"] == FAILED


def test_the_history_shows_the_deployment_while_it_runs(
    monkeypatch, tmp_path, sample_app
):
    """The history knows that a deployment is under way."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    monkeypatch.setattr("deploy_agent.local.run_steps", _slow_steps(0.05))
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    job = client.post("/api/jobs", json={"approver": "cavin.otieno"}).json()
    history = client.get("/api/deployments").json()["deployments"]
    assert any(row["status"] == "running" for row in history)

    wait_for_job(client, job["id"])
    history = client.get("/api/deployments").json()["deployments"]
    row = [item for item in history if item["id"] == job["id"]][0]
    assert row["status"] == "deployed"


def test_a_deployment_that_cannot_start_says_why(monkeypatch, tmp_path, sample_app):
    """A deployment that never starts is refused with the reason of it."""
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    def refuse(plan, approver, **options):
        raise RuntimeError("the registry refused the image")

    app.state.agent.start_deploy = refuse
    response = client.post("/api/jobs", json={"approver": "cavin.otieno"})

    assert response.status_code == 500
    assert "the registry refused the image" in response.json()["detail"]
