"""Tests for the panels of the history and of the source.

The portal shows what the agent deployed, and the source of a deployment
is the first choice of the form. A deployment of the history can be
repeated with one click, and the findings of a service are grouped.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from portal_harness import run_portal

RECORD = {
    "id": "one",
    "plan_id": "plan1",
    "service": "hello-world",
    "namespace": "apps",
    "target": "local",
    "status": "deployed",
    "build_status": "completed",
    "build_result": "succeeded",
    "live_url": "http://localhost:8080",
    "live_url_verified": True,
    "repository": "https://github.com/team/app",
    "provider": "github",
    "branch": "main",
    "environment": "",
    "approver": "cavin",
    "image": "helloworld:20260101-abc123",
    "commit_sha": "a1b2c3d",
    "commit_subject": "feat(app): the login fix",
    "error": "",
    "created_at": "2026-01-01T00:00:00+00:00",
    "updated_at": "2026-01-01T00:00:12+00:00",
    "duration_seconds": 12.0,
    "events": ["the pod started"],
    "findings": [],
    "inputs": {
        "service_name": "hello-world",
        "namespace": "apps",
        "target": "local",
        "repository": "https://github.com/team/app",
        "provider": "github",
        "branch": "main",
        "live_url_host": "app.example.com",
        "container_port": 3000,
    },
}


def _run(tmp_path, body):
    """Run the portal script with a document that answers it.

    The record of one deployment is given to the script, so the test
    reads the page the same way the browser does.
    """
    try:
        return run_portal(tmp_path, "globalThis.record = " + json.dumps(RECORD) + ";" + body)
    except RuntimeError:
        pytest.skip("node is not installed")


def test_the_page_carries_the_history_the_source_and_the_issues():
    """The page holds the panels the reader needs."""
    app = create_app()
    client = TestClient(app)

    page = client.get("/")

    assert page.status_code == 200
    assert 'id="deployments-list"' in page.text
    assert 'id="deployments-refresh"' in page.text
    assert 'id="deployment-service"' in page.text
    assert 'id="source-repository"' in page.text
    assert 'id="source-folder"' in page.text
    assert 'id="source-previous"' in page.text
    assert 'id="issues-list"' in page.text
    assert 'id="environment-button"' in page.text


def test_the_history_is_shown_as_a_row_per_deployment(tmp_path):
    """Every deployment of the history is a row with its state."""
    output = _run(
        tmp_path,
        """
        portal.renderDeployments([globalThis.record]);
        const list = globalThis.elements["deployments-list"];
        const card = list.children[0];
        console.log(JSON.stringify({
          count: list.children.length,
          title: card.children[0].children[0].textContent,
          badge: card.children[0].children[1].textContent,
          facts: card.children[1].textContent,
        }));
        """,
    )

    report = json.loads(output)
    assert report["count"] == 1
    assert report["title"] == "hello-world"
    assert report["badge"] == "deployed"
    assert "approved by: cavin" in report["facts"]
    assert "address answers: http://localhost:8080" in report["facts"]


def test_the_row_names_the_commit_that_went_out(tmp_path):
    """A branch name does not say which code went out."""
    output = _run(
        tmp_path,
        """
        portal.renderDeployments([globalThis.record]);
        const card = globalThis.elements["deployments-list"].children[0];
        console.log(JSON.stringify({
          facts: card.children[1].textContent,
          details: card.children[3].textContent,
        }));
        """
    )

    report = json.loads(output)
    assert "commit: a1b2c3d feat(app): the login fix" in report["facts"]
    assert "commit     : a1b2c3d feat(app): the login fix" in report["details"]


def test_a_failed_deployment_says_why(tmp_path):
    """A deployment that failed carries the reason of the failure."""
    output = _run(
        tmp_path,
        """
        const failed = Object.assign({}, globalThis.record, {
          status: "failed",
          live_url: "",
          live_url_verified: false,
          error: "the image could not be pulled",
        });
        portal.renderDeployments([failed]);
        const card = globalThis.elements["deployments-list"].children[0];
        console.log(JSON.stringify({
          badge: card.children[0].children[1].textContent,
          facts: card.children[1].textContent,
        }));
        """,
    )

    report = json.loads(output)
    assert report["badge"] == "failed"
    assert "the image could not be pulled" in report["facts"]


def test_the_source_choice_shows_the_fields_of_that_source(tmp_path):
    """The source is the first choice, and it decides what is asked."""
    output = _run(
        tmp_path,
        """
        portal.state.source = "folder";
        portal.applySource();
        console.log(JSON.stringify({
          repository: globalThis.elements["source-repository-fields"].hidden,
          folder: globalThis.elements["source-folder-fields"].hidden,
          previous: globalThis.elements["source-previous-fields"].hidden,
          note: globalThis.elements["source-note"].textContent,
          chosen: globalThis.elements["source-folder"].className,
        }));
        """,
    )

    report = json.loads(output)
    assert report["repository"] is True
    assert report["folder"] is False
    assert report["previous"] is True
    assert "folder on this machine" in report["note"]
    assert report["chosen"] == "source chosen"


def test_the_inputs_of_a_deployment_are_put_back_in_the_form(tmp_path):
    """A deployment of the history is one click away."""
    output = _run(
        tmp_path,
        """
        portal.renderDeployments([globalThis.record]);
        const card = globalThis.elements["deployments-list"].children[0];
        await card.children[2].children[1].listeners.click[0]();
        const form = globalThis.elements["plan-form"];
        console.log(JSON.stringify({
          service: form.elements.service.value,
          namespace: form.elements.namespace.value,
          repo: form.elements.repo.value,
          branch: form.elements.branch.value,
          host: form.elements.host.value,
          source: portal.state.source,
          note: globalThis.elements["previous-note"].textContent,
        }));
        """,
    )

    report = json.loads(output)
    assert report["service"] == "hello-world"
    assert report["namespace"] == "apps"
    assert report["repo"] == "https://github.com/team/app"
    assert report["branch"] == "main"
    assert report["host"] == "app.example.com"
    assert report["source"] == "repository"
    assert "one" in report["note"]


def test_the_issues_are_grouped_by_service(tmp_path):
    """A finding that repeats is a problem of the service."""
    output = _run(
        tmp_path,
        """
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
                recommendation: "the finding was seen in 2 deployments of the service",
              },
            ],
          },
        ]);
        const list = globalThis.elements["issues-list"];
        const card = list.children[0];
        console.log(JSON.stringify({
          count: list.children.length,
          title: card.children[0].children[0].textContent,
          badge: card.children[0].children[1].textContent,
          reason: card.children[1].textContent,
          kind: card.children[2].textContent,
        }));
        """,
    )

    report = json.loads(output)
    assert report["count"] == 1
    assert report["title"] == "hello-world: pod_crash"
    assert report["badge"] == "2x"
    assert "the pod crashed on start" in report["reason"]
    assert "cluster" in report["kind"]


def test_the_filters_narrow_the_history(tmp_path):
    """The filters reach the agent with the request."""
    output = _run(
        tmp_path,
        """
        globalThis.elements["deployment-target"].value = "local";
        globalThis.elements["deployment-status"].value = "failed";
        await portal.loadDeployments();
        console.log(JSON.stringify(globalThis.calls.map((call) => call.url)));
        """,
    )

    urls = json.loads(output)
    assert any("target=local" in url and "status=failed" in url for url in urls)


def test_the_environment_of_a_branch_is_deployed_with_its_own_plan(tmp_path):
    """The deployment of an environment names the plan it deploys."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        portal.state.branch = "agent/20260101-abc123";
        globalThis.elements["approver"].value = "cavin";
        globalThis.responses["/api/plans/plan1/environment"] = {
          body: {
            id: "env1",
            request: {
              environment: "agent-20260101-abc123",
              namespace: "hello-world-agent-20260101-abc123",
            },
          },
        };
        globalThis.responses["/api/jobs"] = { body: { id: "job1", status: "deployed" } };
        await globalThis.elements["environment-button"].listeners.click[0]();
        const posts = globalThis.calls.filter((call) => call.method === "POST");
        console.log(JSON.stringify({
          posts: posts,
          note: globalThis.elements["environment-note"].textContent,
        }));
        """,
    )

    report = json.loads(output)
    posts = report["posts"]
    assert posts[0]["url"] == "/api/plans/plan1/environment"
    assert posts[0]["body"]["branch"] == "agent/20260101-abc123"
    assert posts[1]["url"] == "/api/jobs"
    assert posts[1]["body"]["plan_id"] == "env1"
    assert posts[1]["body"]["approver"] == "cavin"
    assert "hello-world-agent-20260101-abc123" in report["note"]
