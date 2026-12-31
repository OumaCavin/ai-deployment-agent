"""Tests for the live view of a deployment in the portal.

A deployment runs in the background, so the panel shows it while it
happens: the state of it and the time it takes, the phases of the run
and the log of it. The result takes the place of the progress when the
deployment is over.
"""

from __future__ import annotations

import json

import pytest

from portal_harness import run_portal


def _run(tmp_path, body):
    """Run the portal script with a document that answers it."""
    try:
        return run_portal(tmp_path, body)
    except RuntimeError:
        pytest.skip("node is not installed")


# The walk over the tree of a panel, so a test can read the phases and
# the log of it.
WALK = """
function walk(node, found) {
  (node.children || []).forEach(function (child) {
    found.push({
      className: child.className,
      text: child.textContent,
      style: child.getAttribute("style"),
    });
    walk(child, found);
  });
  return found;
}
"""

RUNNING_JOB = {
    "id": "job1",
    "plan_id": "plan1",
    "status": "running",
    "live_url": "",
    "approved_by": "cavin",
    "extra": {
        "mode": "local",
        "target": "local",
        "service": "dxintel-mvp",
        "progress": {
            "state": "running",
            "started_at": "2026-12-31T14:34:58.647000+00:00",
            "elapsed_ms": 44000,
            "phases": [
                {
                    "name": "read the source",
                    "state": "done",
                    "duration_ms": 19000,
                    "clock": "14:34:58.647",
                },
                {
                    "name": "build the image",
                    "state": "done",
                    "duration_ms": 3000,
                    "clock": "14:35:17.168",
                },
                {
                    "name": "apply the manifests",
                    "state": "running",
                    "duration_ms": 8000,
                    "clock": "14:35:20.118",
                },
                {
                    "name": "wait for the rollout",
                    "state": "pending",
                    "duration_ms": 0,
                    "clock": "",
                },
            ],
            "log": [
                {"clock": "14:34:58.647", "text": "read the source...", "level": "info"},
                {
                    "clock": "14:35:17.168",
                    "text": "Success: read the source",
                    "level": "info",
                },
                {
                    "clock": "14:35:20.118",
                    "text": "$ kubectl apply -f /tmp/k8s",
                    "level": "info",
                },
            ],
        },
    },
}

DEPLOYED_JOB = {
    "id": "job1",
    "plan_id": "plan1",
    "status": "deployed",
    "live_url": "http://localhost:8080",
    "approved_by": "cavin",
    "extra": {
        "mode": "local",
        "target": "local",
        "service": "dxintel-mvp",
        "image": "localhost:5000/dxintel-mvp:1",
        "namespace": "apps",
        "cluster": "kind-deploy-agent",
        "port": 8080,
        "steps": [
            {
                "purpose": "build the image",
                "command": "docker build .",
                "returncode": 0,
            }
        ],
        "failures": [],
        "live_url_verified": True,
        "port_forward": "kubectl port-forward service/dxintel-mvp -n apps 8080:80",
    },
}


def test_the_panel_shows_the_deployment_that_runs(tmp_path):
    """The reader sees the run: its state, its phases and its log."""
    output = _run(
        tmp_path,
        WALK
        + """
        portal.state.planId = "plan1";
        globalThis.elements["approver"].value = "cavin";
        globalThis.responses["/api/jobs"] = { body: """
        + json.dumps(RUNNING_JOB)
        + """ };
        await globalThis.elements["execute-button"].listeners.click[0]();
        const panel = globalThis.elements["job-output"];
        console.log(JSON.stringify({
          text: panel.textContent,
          heading: globalThis.elements["job-heading"].textContent,
          tree: walk(panel, []),
        }));
        """,
    )

    report = json.loads(output)
    text = report["text"]
    # The head of the run carries the name of it and the time it takes.
    assert "Deployment #job1" in text
    assert "44s" in text
    assert "dxintel-mvp on the local cluster" in text
    assert report["heading"] == "The deployment in progress"

    tree = report["tree"]
    # A spinner stands for a deployment that is under way.
    assert any(
        item["className"] == "live-mark spin" for item in tree
    ), "the run has no spinner"
    # Every phase is named, with the time it took.
    names = [item["text"] for item in tree if "phase-name" in item["className"]]
    assert names == [
        "read the source",
        "build the image",
        "apply the manifests",
        "wait for the rollout",
    ]
    times = [item["text"] for item in tree if "phase-time" in item["className"]]
    assert times == ["19s", "3s", "8s", ""]
    # A phase that worked carries a check, a phase that runs carries a
    # spinner, and a phase that is to come carries nothing.
    marks = [item["className"] for item in tree if "phase-mark" in item["className"]]
    assert marks == [
        "phase-mark done",
        "phase-mark done",
        "phase-mark running",
        "phase-mark pending",
    ]
    # The log of the run carries the time of every line.
    assert "14:34:58.647" in text
    assert "Success: read the source" in text
    assert "$ kubectl apply -f /tmp/k8s" in text


def test_the_portal_watches_the_deployment_until_it_is_over(tmp_path):
    """The panel reads the job again and again while the run works."""
    output = _run(
        tmp_path,
        WALK
        + """
        portal.state.planId = "plan1";
        portal.state.pollMs = 10;
        globalThis.elements["approver"].value = "cavin";
        globalThis.responses["/api/jobs"] = { body: """
        + json.dumps(RUNNING_JOB)
        + """ };
        globalThis.responses["/api/jobs/job1"] = { body: """
        + json.dumps(DEPLOYED_JOB)
        + """ };
        globalThis.responses["/api/deployments"] = { body: { deployments: [] } };
        await globalThis.elements["execute-button"].listeners.click[0]();
        await new Promise(function (resolve) { setTimeout(resolve, 300); });
        const panel = globalThis.elements["job-output"];
        console.log(JSON.stringify({
          text: panel.textContent,
          heading: globalThis.elements["job-heading"].textContent,
          reads: globalThis.calls
            .map(function (call) { return call.url; })
            .filter(function (url) { return url.indexOf("/api/jobs/job1") === 0; }),
        }));
        """,
    )

    report = json.loads(output)
    # The job was read again while the deployment ran.
    assert report["reads"], "the deployment was not watched"
    # The result took the place of the progress.
    assert report["heading"] == "The result of the deployment"
    assert "the workload was deployed on the local cluster" in report["text"]
    assert "Deployment #job1" not in report["text"]


def test_the_time_of_a_deployment_is_read_the_way_a_build_reads_it(tmp_path):
    """A long run is read in minutes and seconds."""
    output = _run(
        tmp_path,
        """
        console.log(JSON.stringify({
          seconds: portal.elapsedText(44000),
          minutes: portal.elapsedText(76000),
          nothing: portal.elapsedText(0),
        }));
        """,
    )

    report = json.loads(output)
    assert report["seconds"] == "44s"
    assert report["minutes"] == "1m 16s"
    assert report["nothing"] == "0s"


def test_a_deployment_of_the_cloud_path_is_watched_too(tmp_path):
    """A pipeline that runs is a deployment that runs."""
    running = dict(RUNNING_JOB)
    running["status"] = "pipeline_created"
    running["extra"] = dict(RUNNING_JOB["extra"])
    running["extra"]["target"] = "cloud"
    output = _run(
        tmp_path,
        WALK
        + """
        portal.state.planId = "plan1";
        globalThis.elements["approver"].value = "cavin";
        globalThis.responses["/api/jobs"] = { body: """
        + json.dumps(running)
        + """ };
        await globalThis.elements["execute-button"].listeners.click[0]();
        const panel = globalThis.elements["job-output"];
        console.log(JSON.stringify({
          text: panel.textContent,
          heading: globalThis.elements["job-heading"].textContent,
        }));
        """,
    )

    report = json.loads(output)
    assert report["heading"] == "The deployment in progress"
    assert "dxintel-mvp on the pipeline of the cloud path" in report["text"]
