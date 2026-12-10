"""Tests for the panels that ask for values and recommend a step.

The portal runs in the browser, so the script is read by node with a
document that answers the questions the script asks. A click on a step
must reach the agent, and the values the operator types must reach the
cluster and nowhere else.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from deploy_agent.api import create_app

PORTAL_SCRIPT = (
    __import__("pathlib").Path(__file__).resolve().parents[1]
    / "src"
    / "deploy_agent"
    / "portal"
    / "app.js"
)

HARNESS = """
const elements = {};
function makeElement(tag) {
  const element = {
    tagName: tag,
    value: "",
    textContent: "",
    className: "",
    disabled: false,
    files: [],
    children: [],
    attributes: {},
    listeners: {},
    addEventListener: function (name, handler) {
      element.listeners[name] = element.listeners[name] || [];
      element.listeners[name].push(handler);
    },
    appendChild: function (child) {
      element.children.push(child);
      return child;
    },
    querySelectorAll: function () {
      return [];
    },
    setAttribute: function (name, value) {
      element.attributes[name] = value;
    },
    getAttribute: function (name) {
      return element.attributes[name] === undefined ? null : element.attributes[name];
    },
    focus: function () {},
  };
  return element;
}
globalThis.elements = elements;
globalThis.document = {
  getElementById: function (id) {
    if (!elements[id]) {
      elements[id] = makeElement("input");
      elements[id].id = id;
    }
    return elements[id];
  },
  createElement: function (tag) {
    return makeElement(tag);
  },
};
globalThis.window = {
  localStorage: { getItem: function () { return null; }, setItem: function () {} },
};
globalThis.calls = [];
globalThis.responses = {};
globalThis.fetch = async function (url, options) {
  globalThis.calls.push({
    url: url,
    method: (options && options.method) || "GET",
    body: options && options.body ? JSON.parse(options.body) : null,
  });
  const response = globalThis.responses[url];
  if (!response) {
    return { ok: true, json: async function () { return {}; } };
  }
  return {
    ok: response.ok !== false,
    json: async function () { return response.body || {}; },
  };
};
"""


def _run(tmp_path, body):
    """Run the portal script with a document that answers it."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    harness = tmp_path / "harness.js"
    harness.write_text(
        HARNESS
        + "const portal = require(process.argv[2]);\n"
        + "(async function () {\n"
        + body
        + "\n})().catch(function (error) { console.error(error); process.exit(1); });\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [node, str(harness), str(PORTAL_SCRIPT)],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_the_page_carries_the_two_panels(tmp_path):
    """The portal asks for the values and offers the recommendation."""
    app = create_app()
    client = TestClient(app)

    page = client.get("/")

    assert page.status_code == 200
    assert "Recommended next step" in page.text
    assert "Values the application reads" in page.text
    assert 'id="secret-form"' in page.text
    assert 'id="suggestion-list"' in page.text
    assert 'type="password"' in page.text


def test_a_step_that_acts_on_the_cluster_runs_under_the_approval(tmp_path):
    """A click on a step of the cluster reaches the agent."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        portal.state.jobId = "job1";
        globalThis.elements.approver.value = "cavin.otieno";
        globalThis.responses["/api/jobs/job1/remediate"] = { body: { id: "job1" } };
        globalThis.responses["/api/jobs/job1/suggestion"] = { body: { suggestions: [] } };
        await portal.runSuggestion({
          id: "CrashLoopBackOff-rollout_undo",
          title: "Roll the deployment back",
          kind: "cluster",
          confidence: "high",
          reason: "the rollout failed",
        });
        console.log(JSON.stringify(globalThis.calls));
        """,
    )

    calls = json.loads(output)
    posts = [call for call in calls if call["method"] == "POST"]
    assert posts[0]["url"] == "/api/jobs/job1/remediate"
    assert posts[0]["body"] == {
        "action_id": "CrashLoopBackOff-rollout_undo",
        "approver": "cavin.otieno",
    }


def test_a_step_that_needs_an_approver_asks_for_one(tmp_path):
    """A change without a name of a person is not made."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        portal.state.jobId = "job1";
        globalThis.elements.approver.value = "";
        await portal.runSuggestion({
          id: "CrashLoopBackOff-rollout_undo",
          title: "Roll the deployment back",
          kind: "cluster",
          confidence: "high",
        });
        console.log(JSON.stringify({
          calls: globalThis.calls,
          note: globalThis.elements["suggestion-note"].textContent,
        }));
        """,
    )

    result = json.loads(output)
    assert [call for call in result["calls"] if call["method"] == "POST"] == []
    assert "approver" in result["note"]


def test_the_step_of_the_values_opens_the_panel_of_the_values(tmp_path):
    """The values belong to the operator, so the panel asks for them."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.responses["/api/plans/plan1/secret"] = {
          body: {
            secret: "tour-values",
            namespace: "apps-tour",
            required: ["SUPABASE_URL", "STRIPE_SECRET_KEY"],
            present: [],
            absent: ["SUPABASE_URL", "STRIPE_SECRET_KEY"],
          },
        };
        await portal.runSuggestion({
          id: "create_secret",
          title: "create the secret tour-values",
          kind: "secret",
          confidence: "high",
          keys: ["SUPABASE_URL", "STRIPE_SECRET_KEY"],
        });
        const fields = globalThis.elements["secret-fields"];
        console.log(JSON.stringify({
          note: globalThis.elements["suggestion-note"].textContent,
          labels: fields.children.length,
          keys: fields.children.map(function (label) {
            return label.children[0].getAttribute("data-key");
          }),
          secretNote: globalThis.elements["secret-note"].textContent,
        }));
        """,
    )

    result = json.loads(output)
    assert result["labels"] == 2
    assert result["keys"] == ["SUPABASE_URL", "STRIPE_SECRET_KEY"]
    assert "tour-values" in result["secretNote"]
    assert "supply the values" in result["note"]


def test_a_step_of_the_repository_is_never_run_by_the_agent(tmp_path):
    """The source of an application is not the agent's to change."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        await portal.runSuggestion({
          id: "declare:@supabase/supabase-js",
          title: "declare @supabase/supabase-js",
          kind: "repository",
          confidence: "high",
          command: "npm install @supabase/supabase-js --save",
        });
        console.log(JSON.stringify({
          calls: globalThis.calls,
          note: globalThis.elements["suggestion-note"].textContent,
        }));
        """,
    )

    result = json.loads(output)
    assert [call for call in result["calls"] if call["method"] == "POST"] == []
    assert "repository" in result["note"]


def test_the_values_reach_the_agent_and_the_approver_with_them(tmp_path):
    """The form sends the values and the name of the person who approved them."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.elements["secret-approver"].value = "cavin.otieno";
        const input = {
          value: "https://example.supabase.co",
          getAttribute: function (name) {
            return name === "data-key" ? "SUPABASE_URL" : null;
          },
        };
        globalThis.elements["secret-fields"].querySelectorAll = function () {
          return [input];
        };
        globalThis.responses["/api/plans/plan1/secret"] = {
          body: {
            secret: "tour-values",
            namespace: "apps-tour",
            required: ["SUPABASE_URL"],
            present: [],
            absent: [],
            keys: ["SUPABASE_URL"],
          },
        };
        await globalThis.elements["secret-form"].listeners.submit[0]({
          preventDefault: function () {},
        });
        console.log(JSON.stringify({
          calls: globalThis.calls,
          note: globalThis.elements["secret-note"].textContent,
          cleared: input.value,
        }));
        """,
    )

    result = json.loads(output)
    posted = [call for call in result["calls"] if call["method"] == "POST"]
    assert posted[0]["url"] == "/api/plans/plan1/secret"
    assert posted[0]["body"] == {
        "values": {"SUPABASE_URL": "https://example.supabase.co"},
        "approver": "cavin.otieno",
    }
    # The field is cleared, so the value does not stay in the browser.
    assert result["cleared"] == ""
    assert "tour-values" in result["note"]


def test_the_file_of_the_values_is_read_in_the_browser(tmp_path):
    """The file is parsed the same way the command line parses it."""
    output = _run(
        tmp_path,
        """
        const values = portal.parseValues(
          "# the values\\nSUPABASE_URL=https://example.supabase.co\\n" +
          "STRIPE_SECRET_KEY=\\"sk_test_123\\"\\n\\nnot a value\\n"
        );
        console.log(JSON.stringify(values));
        """,
    )

    assert json.loads(output) == {
        "SUPABASE_URL": "https://example.supabase.co",
        "STRIPE_SECRET_KEY": "sk_test_123",
    }


def test_the_step_is_described_for_the_reader(tmp_path):
    """The description names the step, the confidence and where the change lives."""
    output = _run(
        tmp_path,
        """
        console.log(portal.describeSuggestion({
          id: "create_secret",
          title: "create the secret tour-values",
          kind: "secret",
          confidence: "high",
          reason: "the application reads these values before it serves",
          keys: ["SUPABASE_URL"],
        }));
        """,
    )

    assert "[high] create the secret tour-values" in output
    assert "the values the application reads" in output
    assert "SUPABASE_URL" in output
