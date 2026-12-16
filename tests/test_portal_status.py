"""Tests for the packaged readings of the portal.

A failure is packaged, so the reader knows what happened and what to do
about it. The decisions of the agent carry a colour, and the steps of a
deployment are read as a line of progress.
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


# The walk over the tree of a panel, so a test can read the badges and
# the events of it.
WALK = """
function walk(node, found) {
  (node.children || []).forEach(function (child) {
    if (child.className && child.className.indexOf("badge ") >= 0) {
      found.push({ text: child.textContent, className: child.className });
    }
    if (child.className && child.className.indexOf("event-dot") >= 0) {
      found.push({ text: "", className: child.className });
    }
    if (child.className && child.className.indexOf("progress-fill") >= 0) {
      found.push({ text: child.getAttribute("style"), className: child.className });
    }
    walk(child, found);
  });
  return found;
}
"""


def test_a_failure_of_the_plan_is_packaged_in_the_portal(tmp_path):
    """The reader sees the reason of the failure and what to do about it.

    The failure belongs to the panel that asked for the plan, because the
    deployment it would have opened does not exist yet.
    """
    output = _run(
        tmp_path,
        WALK
        + """
        globalThis.responses["/api/plans"] = {
          ok: false,
          body: {
            detail: "the agent could not read the repository: no branch main",
            error: {
              kind: "repository",
              title: "The repository could not be read",
              reason: "the agent could not read the repository: no branch main",
              hint: "check the branch of the repository",
              detail: "github clone failed: no branch main",
            },
          },
        };
        await globalThis.elements["plan-form"].listeners.submit[0]({
          preventDefault: function () {},
        });
        const panel = globalThis.elements["plan-error"];
        console.log(JSON.stringify({
          text: panel.textContent,
          badges: walk(panel, []),
          className: panel.children[0].className,
        }));
        """,
    )

    report = json.loads(output)
    assert "The repository could not be read" in report["text"]
    assert "the agent could not read the repository" in report["text"]
    assert "check the branch of the repository" in report["text"]
    # The kind of the failure is a badge, and it carries the colour of
    # the decision.
    assert any(
        badge["text"] == "repository" and "warn" in badge["className"]
        for badge in report["badges"]
    )
    assert "error-card" in report["className"]


def test_the_result_of_the_deployment_carries_the_decisions(tmp_path):
    """The state of the deployment is a badge, and it has a colour."""
    output = _run(
        tmp_path,
        WALK
        + """
        portal.state.planId = "plan1";
        globalThis.elements["approver"].value = "cavin";
        globalThis.responses["/api/jobs"] = {
          body: {
            id: "job1",
            plan_id: "plan1",
            status: "failed",
            live_url: "",
            approved_by: "cavin",
            extra: {
              mode: "local",
              image: "localhost:5000/tour:1",
              namespace: "apps",
              cluster: "kind-deploy-agent",
              port: 8080,
              steps: [
                { purpose: "build the image", command: "docker build .", returncode: 0 },
                { purpose: "push the image", command: "docker push .", returncode: 0 },
                { purpose: "apply the manifests", command: "kubectl apply .", returncode: 1 }
              ],
              failures: ["apply the manifests: the namespace was not found"],
            },
          },
        };
        await globalThis.elements["execute-button"].listeners.click[0]();
        const panel = globalThis.elements["job-output"];
        console.log(JSON.stringify({
          text: panel.textContent,
          badges: walk(panel, []),
        }));
        """,
    )

    report = json.loads(output)
    badges = report["badges"]
    assert any(
        badge["text"] == "failed" and "badge bad" in badge["className"]
        for badge in badges
    )
    # The steps of the deployment are read as a line of progress.
    progress = [badge for badge in badges if "progress-fill" in badge["className"]]
    assert progress, "the progress of the deployment is missing"
    assert "width: 67%" in progress[0]["text"]
    assert "2 of 3 steps succeeded" in report["text"]
    # Every event carries the colour of its own outcome.
    dots = [badge for badge in badges if "event-dot" in badge["className"]]
    assert len(dots) == 3
    assert sum(1 for dot in dots if "event-dot ok" in dot["className"]) == 2
    assert sum(1 for dot in dots if "event-dot bad" in dot["className"]) == 1


def test_the_findings_are_cards_with_the_colour_of_their_severity(tmp_path):
    """A finding carries its severity as a badge."""
    output = _run(
        tmp_path,
        WALK
        + """
        portal.state.planId = "plan1";
        globalThis.elements["approver"].value = "cavin";
        globalThis.responses["/api/jobs"] = {
          body: { id: "job1", plan_id: "plan1", status: "deployed", extra: {} },
        };
        globalThis.responses["/api/jobs/job1/observe"] = {
          body: {
            id: "job1",
            status: "deployed",
            findings: [
              {
                signature: "out_of_memory",
                severity: "error",
                summary: "the container was killed for exceeding its limit",
                evidence: ["the pod was restarted"],
                proposed_actions: ["raise the memory limit"],
              },
            ],
          },
        };
        globalThis.responses["/api/jobs/job1/remediation"] = {
          body: {
            actions: [
              {
                id: "a1",
                kind: "increase_memory_limit",
                risk: "low",
                description: "raise the memory limit of the workload",
                command: "kubectl set resources deployment hello-world",
              },
            ],
          },
        };
        await globalThis.elements["execute-button"].listeners.click[0]();
        await globalThis.elements["observe-button"].listeners.click[0]();
        const findings = globalThis.elements["findings-output"];
        const actions = globalThis.elements["remediation-output"];
        console.log(JSON.stringify({
          findings: findings.textContent,
          actions: actions.textContent,
          badges: walk(findings, []).concat(walk(actions, [])),
        }));
        """,
    )

    report = json.loads(output)
    assert "out_of_memory" in report["findings"]
    assert "the container was killed for exceeding its limit" in report["findings"]
    assert any(
        badge["text"] == "error" and "badge bad" in badge["className"]
        for badge in report["badges"]
    )
    assert any(
        badge["text"] == "low risk" and "badge ok" in badge["className"]
        for badge in report["badges"]
    )


def test_the_plan_is_a_card_with_the_decisions_of_it(tmp_path):
    """The plan names what it deploys before it names anything else."""
    output = _run(
        tmp_path,
        WALK
        + """
        globalThis.responses["/api/plans"] = {
          body: {
            id: "plan1",
            request: { target: "local", service_name: "tour", namespace: "apps" },
            stack: {
              language: "node",
              framework: "express",
              startup_values: ["SUPABASE_URL", "STRIPE_SECRET_KEY"],
              evidence: ["the package.json names express"],
            },
            findings: [],
          },
        };
        await globalThis.elements["plan-form"].listeners.submit[0]({
          preventDefault: function () {},
        });
        const panel = globalThis.elements["plan-output"];
        console.log(JSON.stringify({
          text: panel.textContent,
          badges: walk(panel, []),
        }));
        """,
    )

    report = json.loads(output)
    assert "The plan of tour" in report["text"]
    assert "the package.json names express" in report["text"]
    badges = report["badges"]
    assert any(badge["text"] == "local" for badge in badges)
    assert any(badge["text"] == "2 values" for badge in badges)
    assert any(
        badge["text"] == "no finding" and "badge ok" in badge["className"]
        for badge in badges
    )
