"""Tests for the tabs and the panels that appear with their dependency.

The page carries three panels: the history, the form of a new deployment
and the deployment of the page. A tab appears when the panel behind it has
content, and a panel appears when the thing it depends on exists.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from portal_harness import run_portal


def _run(tmp_path, body):
    """Run the portal script with a document that answers it."""
    try:
        return run_portal(tmp_path, body)
    except RuntimeError:
        pytest.skip("node is not installed")


def test_the_page_carries_three_panels():
    """The page holds the history, the form and the deployment."""
    app = create_app()
    client = TestClient(app)

    page = client.get("/")

    assert page.status_code == 200
    assert 'id="history-panel"' in page.text
    assert 'id="plan-form"' in page.text
    assert 'id="workbench"' in page.text
    assert 'id="history-tabs"' in page.text
    assert 'id="work-tabs"' in page.text
    assert 'id="history-tab-issues"' in page.text
    assert 'id="work-tab-plan"' in page.text
    assert 'id="work-tab-findings"' in page.text


def test_the_deployment_waits_for_its_plan():
    """The deployment of the page is closed until a plan exists."""
    app = create_app()
    client = TestClient(app)

    page = client.get("/")

    assert 'id="workbench" hidden' in page.text
    assert 'id="work-view-plan" role="tabpanel"' in page.text
    assert 'data-ready="false"' in page.text


def test_the_plan_opens_the_deployment(tmp_path):
    """A plan names the deployment and opens its first tab."""
    output = _run(
        tmp_path,
        """
        globalThis.elements["workbench"].hidden = true;
        globalThis.responses["/api/plans"] = {
          body: {
            id: "plan1",
            request: {
              target: "local",
              service_name: "hello-world",
              namespace: "apps",
              extra_prompts: [],
            },
            findings: ["the plan carries a finding"],
          },
        };
        globalThis.responses["/api/plans/plan1/secret"] = {
          body: { required: [], absent: [] },
        };
        globalThis.responses["/api/plans/plan1/suggestion"] = {
          body: { suggestions: [] },
        };
        const form = globalThis.elements["plan-form"];
        await form.listeners.submit[0]({ preventDefault: function () {} });
        console.log(JSON.stringify({
          hidden: globalThis.elements["workbench"].hidden,
          title: globalThis.elements["work-title"].textContent,
          plan: globalThis.elements["work-tab-plan"].className,
          changes: globalThis.elements["work-tab-changes"].hidden,
          findings: globalThis.elements["work-tab-findings"].hidden,
          bar: globalThis.elements["work-tabs"].hidden,
        }));
        """,
    )

    report = json.loads(output)
    assert report["hidden"] is False
    assert "hello-world" in report["title"]
    assert "local" in report["title"]
    assert report["plan"] == "tab selected"
    assert report["changes"] is False
    assert report["findings"] is True
    assert report["bar"] is False


def test_the_findings_appear_after_the_observation(tmp_path):
    """The findings are a view that follows the observation of the job."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.elements["approver"].value = "cavin";
        globalThis.responses["/api/jobs"] = {
          body: { id: "job1", status: "deployed", live_url: "http://localhost:8080" },
        };
        globalThis.responses["/api/jobs/job1/observe"] = {
          body: { id: "job1", status: "deployed", findings: [] },
        };
        globalThis.responses["/api/jobs/job1/remediation"] = { body: { actions: [] } };
        globalThis.responses["/api/jobs/job1/suggestion"] = { body: { suggestions: [] } };
        await globalThis.elements["execute-button"].listeners.click[0]();
        await globalThis.elements["observe-button"].listeners.click[0]();
        console.log(JSON.stringify({
          findings: globalThis.elements["work-tab-findings"].hidden,
          selected: globalThis.elements["work-tab-findings"].className,
        }));
        """,
    )

    report = json.loads(output)
    assert report["findings"] is False
    assert report["selected"] == "tab selected"


def test_the_issues_tab_appears_with_a_finding(tmp_path):
    """The issues are a view of the history, and they count the findings."""
    output = _run(
        tmp_path,
        """
        portal.markReady("history-view-deployments", true);
        portal.renderIssues([
          {
            service: "hello-world",
            deployments: 2,
            issues: [
              {
                signature: "pod_crash",
                summary: "the pod crashed on start",
                severity: "error",
                fix_scope: "cluster",
                count: 2,
                repeated: true,
                recommendation: "the finding was seen in 2 deployments",
              },
            ],
          },
        ]);
        console.log(JSON.stringify({
          hidden: globalThis.elements["history-tab-issues"].hidden,
          label: globalThis.elements["history-tab-issues"].textContent,
          bar: globalThis.elements["history-tabs"].hidden,
        }));
        """,
    )

    report = json.loads(output)
    assert report["hidden"] is False
    assert report["label"] == "Issues (1)"
    assert report["bar"] is False


def test_a_tab_bar_with_one_tab_is_not_shown(tmp_path):
    """The history carries one tab until a service has a finding."""
    output = _run(
        tmp_path,
        """
        portal.markReady("history-view-deployments", true);
        portal.selectTab("history", "history-tab-deployments");
        console.log(JSON.stringify({
          bar: globalThis.elements["history-tabs"].hidden,
          issues: globalThis.elements["history-tab-issues"].hidden,
          deployments: globalThis.elements["history-tab-deployments"].hidden,
          view: globalThis.elements["history-view-deployments"].hidden,
        }));
        """,
    )

    report = json.loads(output)
    assert report["bar"] is True
    assert report["issues"] is True
    assert report["deployments"] is False
    assert report["view"] is False


def test_a_tab_opens_its_view(tmp_path):
    """A click opens the view behind the tab and closes the others."""
    output = _run(
        tmp_path,
        """
        portal.markReady("work-view-plan", true);
        portal.markReady("work-view-findings", true);
        portal.selectTab("work", "work-tab-plan");
        await globalThis.elements["work-tab-findings"].listeners.click[0]();
        console.log(JSON.stringify({
          findings: globalThis.elements["work-view-findings"].hidden,
          plan: globalThis.elements["work-view-plan"].hidden,
          selected: globalThis.elements["work-tab-findings"].className,
        }));
        """,
    )

    report = json.loads(output)
    assert report["findings"] is False
    assert report["plan"] is True
    assert report["selected"] == "tab selected"
