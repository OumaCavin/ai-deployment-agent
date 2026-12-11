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

def _app(tmp_path):
    """An application that reads two values before it serves."""
    root = tmp_path / "tour"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps(
            {
                "name": "tour",
                "version": "1.0.0",
                "scripts": {"start": "node server.js"},
                "dependencies": {"express": "^4.18.0"},
            }
        ),
        encoding="utf-8",
    )
    (root / "server.js").write_text(
        "const express = require('express');\n"
        "const supabase = process.env.SUPABASE_URL;\n"
        "const app = express();\n"
        "app.listen(process.env.PORT || 3000);\n",
        encoding="utf-8",
    )
    return root


PORTAL_SCRIPT = (
    __import__("pathlib").Path(__file__).resolve().parents[1]
    / "src"
    / "deploy_agent"
    / "portal"
    / "app.js"
)

HARNESS = r"""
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
    elements: {},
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
    querySelectorAll: function (selector) {
      if (selector.indexOf("[") >= 0) {
        // The groups of the fields of a path carry an attribute.
        const attribute = selector.replace(/[\[\]]/g, "");
        return element.children.filter(function (child) {
          return child.getAttribute(attribute) !== null;
        });
      }
      const name = selector.replace(".", "");
      return element.children.filter(function (child) {
        if (name === "input") {
          return child.tagName === "input";
        }
        return child.className === name || child.className.indexOf(name) >= 0;
      });
    },
    querySelector: function (selector) {
      const name = selector.replace(".", "");
      const found = element.children.find(function (child) {
        return child.className === name || child.className.indexOf(name) >= 0;
      });
      return found || null;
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
    if (id === "plan-form") {
      if (!elements[id].elements.changeTarget) {
        // The form carries the select that names where a change lands.
        elements[id].elements.changeTarget = {
          options: [
            { value: "local", disabled: false },
            { value: "remote", disabled: false },
            { value: "both", disabled: false },
          ],
        };
      }
      if (!elements[id].elements.target) {
        // The form carries the select that names the deployment path.
        elements[id].elements.target = { value: "cloud" };
      }
      if (!elements[id].children.length) {
        // The fields of the paths that are not chosen are hidden, so the
        // form holds the two groups of them.
        const local = makeElement("div");
        local.setAttribute("data-paths", "local cloud");
        const cloud = makeElement("div");
        cloud.setAttribute("data-paths", "cloud");
        elements[id].children = [local, cloud];
      }
    }
    return elements[id];
  },
  createElement: function (tag) {
    return makeElement(tag);
  },
};
globalThis.stored = {};
globalThis.window = {
  localStorage: {
    getItem: function (key) {
      return globalThis.stored[key] === undefined ? null : globalThis.stored[key];
    },
    setItem: function (key, value) {
      globalThis.stored[key] = value;
    },
  },
};
globalThis.document.documentElement = {
  attributes: {},
  setAttribute: function (name, value) { this.attributes[name] = value; },
  getAttribute: function (name) {
    return this.attributes[name] === undefined ? null : this.attributes[name];
  },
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


def test_the_theme_button_switches_the_theme(tmp_path):
    """The reader chooses the colours of the page, and the choice is kept."""
    output = _run(
        tmp_path,
        """
        console.log(JSON.stringify({ theme: portal.currentTheme() }));
        await globalThis.elements["theme-button"].listeners.click[0]();
        console.log(JSON.stringify({
          theme: portal.currentTheme(),
          stored: globalThis.stored,
          label: globalThis.elements["theme-button"].textContent,
        }));
        """,
    )

    lines = output.split("\n")
    before = json.loads(lines[0])
    after = json.loads(lines[1])
    assert before["theme"] == "dark"
    assert after["theme"] == "light"
    assert after["stored"]["portal-theme"] == "light"
    assert after["label"] == "Dark theme"


def test_the_page_carries_the_theme_button(tmp_path):
    """The portal offers the choice of the colours."""
    app = create_app()
    client = TestClient(app)

    page = client.get("/")

    assert page.status_code == 200
    assert 'id="theme-button"' in page.text
    assert "data-theme" in page.text


def test_the_stylesheet_carries_both_themes(tmp_path):
    """The light theme and the dark one live in the same stylesheet."""
    styles = (PORTAL_SCRIPT.parent / "styles.css").read_text(encoding="utf-8")

    assert ':root[data-theme="light"]' in styles
    assert "--bg:" in styles
    assert "--panel:" in styles
    assert "#0d1016" not in styles.split(":root[data-theme")[1]


def test_the_path_hides_the_fields_of_the_other_paths(tmp_path):
    """The path is the first choice, and it decides what the form carries."""
    output = _run(
        tmp_path,
        """
        const form = globalThis.elements["plan-form"];
        const report = {};
        ["cloud", "local", "vm"].forEach(function (path) {
          form.elements.target.value = path;
          portal.applyPath();
          report[path] = form.querySelectorAll("[data-paths]").map(function (group) {
            return group.getAttribute("data-paths") + "=" + (group.hidden === true);
          });
        });
        console.log(JSON.stringify(report));
        """,
    )

    report = json.loads(output)
    assert report["cloud"] == ["local cloud=false", "cloud=false"]
    assert report["local"] == ["local cloud=false", "cloud=true"]
    assert report["vm"] == ["local cloud=true", "cloud=true"]


def test_the_plan_carries_the_fields_of_its_own_path(tmp_path):
    """A machine holds no pipeline, so the plan carries no connection."""
    output = _run(
        tmp_path,
        """
        globalThis.responses["/api/plans"] = {
          body: { id: "plan1", request: { target: "vm", extra_prompts: [] } },
        };
        globalThis.responses["/api/plans/plan1/secret"] = { body: {} };
        globalThis.responses["/api/plans/plan1/suggestion"] = { body: {} };
        globalThis.elements["plan-form"].elements.target.value = "vm";
        const form = globalThis.elements["plan-form"];
        await form.listeners.submit[0]({ preventDefault: function () {} });
        console.log(JSON.stringify(globalThis.calls));
        """,
    )

    calls = json.loads(output)
    body = [call for call in calls if call["url"] == "/api/plans"][0]["body"]
    assert body["target"] == "vm"
    assert "kubeconfig" not in body
    assert "service_connections" not in body
    assert "workspace_repository" not in body


def test_the_instruction_is_added_to_the_deployment(tmp_path):
    """The instruction of the operator reaches the agent."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.responses["/api/plans/plan1/prompt"] = {
          body: { extra_prompts: ["always name the health route"] },
        };
        globalThis.elements["prompt-text"].value = "always name the health route";
        await globalThis.elements["prompt-button"].listeners.click[0]();
        console.log(JSON.stringify({
          calls: globalThis.calls,
          note: globalThis.elements["prompt-note"].textContent,
          list: globalThis.elements["prompt-list"].textContent,
        }));
        """,
    )

    result = json.loads(output)
    posts = [call for call in result["calls"] if call["method"] == "POST"]
    assert posts[0]["url"] == "/api/plans/plan1/prompt"
    assert posts[0]["body"] == {"text": "always name the health route"}
    assert "always name the health route" in result["list"]


def test_the_form_offers_only_the_targets_the_agent_can_act_on(tmp_path):
    """A target the agent cannot act on is not offered."""
    output = _run(
        tmp_path,
        """
        globalThis.responses["/api/settings"] = {
          body: { repository: { local_enabled: true, remote_enabled: false } },
        };
        await portal.loadSettings();
        const select = globalThis.elements["plan-form"].elements.changeTarget;
        console.log(JSON.stringify({
          modes: globalThis.elements["change-modes"].textContent,
          options: select.options.map(function (option) {
            return { value: option.value, disabled: option.disabled };
          }),
        }));
        """,
    )

    result = json.loads(output)
    assert result["options"][0] == {"value": "local", "disabled": False}
    assert result["options"][1] == {"value": "remote", "disabled": True}
    assert result["options"][2] == {"value": "both", "disabled": True}
    assert "working copy" in result["modes"]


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
            return label.children[0].value;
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


def test_a_step_of_the_repository_runs_in_the_checkout_of_the_source(tmp_path):
    """The command changes the source, so it never runs in a cluster."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.elements["change-approver"].value = "cavin.otieno";
        globalThis.responses["/api/plans/plan1/repository-step"] = {
          body: {
            step: "declare:helmet",
            command: "npm install helmet --save",
            root: "/home/cavin/.deploy-agent/work/plan1/source",
            diff: "package.json | 1 +",
            changed: true,
            target: "local",
          },
        };
        await portal.runSuggestion({
          id: "declare:helmet",
          title: "declare helmet in the manifest of the application",
          kind: "repository",
          confidence: "high",
          command: "npm install helmet --save",
        });
        console.log(JSON.stringify({
          calls: globalThis.calls,
          note: globalThis.elements["suggestion-note"].textContent,
          change: globalThis.elements["change-output"].textContent,
          target: globalThis.elements["change-target"].textContent,
        }));
        """,
    )

    result = json.loads(output)
    posts = [call for call in result["calls"] if call["method"] == "POST"]
    assert posts[0]["url"] == "/api/plans/plan1/repository-step"
    assert posts[0]["body"]["step_id"] == "declare:helmet"
    assert posts[0]["body"]["approver"] == "cavin.otieno"
    assert result["change"] == "package.json | 1 +"
    assert "local" in result["target"]


def test_a_step_of_the_repository_needs_the_approver_of_the_change(tmp_path):
    """The approval of a change is not the approval of the deployment."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.elements["change-approver"].value = "";
        await portal.runSuggestion({
          id: "declare:helmet",
          title: "declare helmet in the manifest of the application",
          kind: "repository",
          confidence: "high",
          command: "npm install helmet --save",
        });
        console.log(JSON.stringify({
          calls: globalThis.calls,
          note: globalThis.elements["suggestion-note"].textContent,
        }));
        """,
    )

    result = json.loads(output)
    assert [call for call in result["calls"] if call["method"] == "POST"] == []
    assert "approver of the change" in result["note"]


def test_the_values_reach_the_agent_and_the_approver_with_them(tmp_path):
    """The form sends the values and the name of the person who approved them."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.elements["secret-approver"].value = "cavin.otieno";
        const name = { value: "SUPABASE_URL" };
        const value = { value: "https://example.supabase.co" };
        const row = {
          querySelector: function (selector) {
            return selector === ".field-key" ? name : value;
          },
        };
        globalThis.elements["secret-fields"].querySelectorAll = function () {
          return [row];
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
          cleared: value.value,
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

class RecordingCluster:
    """A cluster that records the context it was built with."""

    instances: list = []

    def __init__(self, settings=None, runner=None) -> None:
        self.settings = settings
        self.executed: list[list[str]] = []
        self.states = [
            {
                "name": "tour-abc123",
                "phase": "Running",
                "reason": "",
                "message": "",
                "restarts": 7,
                "last_exit_code": 137,
                "last_reason": "OOMKilled",
            }
        ]
        RecordingCluster.instances.append(self)

    def contexts(self):
        return ["kind-deploy-agent"]

    def current_context(self):
        return "kind-deploy-agent"

    def probe(self, args, context="", namespace=None):
        return 0, "node/kind-deploy-agent-control-plane"

    def port_forward(self, service, namespace, local_port=8080, remote_port=80, context=""):
        return 4321, ""

    def pod_states(self, namespace, selector=None):
        return list(self.states)

    def events(self, namespace, selector=None):
        return []

    def logs(self, namespace, pod, previous=False, tail=200):
        return ""

    def ingress_host(self, namespace, ingress):
        return "app.example.com"

    def secret_keys(self, namespace, name):
        return []

    def run_admin(self, args, namespace=None):
        self.executed.append(list(args))
        return "ok"


def test_the_change_of_the_panel_reaches_the_cluster_of_the_job(monkeypatch, tmp_path):
    """The cluster of the deployment is not always the default one."""
    from test_portal_local import _successful_steps

    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", RecordingCluster)
    _successful_steps(monkeypatch)
    RecordingCluster.instances.clear()
    app = create_app()
    client = TestClient(app)

    plan = client.post(
        "/api/plans",
        json={
            "repository": {"provider": "local", "url": str(_app(tmp_path)), "branch": "main"},
            "service_name": "tour",
            "namespace": "apps-tour",
            "target": "local",
            "context": "kind-other",
            "kubeconfig": "/tmp/kubeconfig-other.yaml",
        },
    )
    assert plan.status_code == 200
    job = client.post("/api/jobs", json={"approver": "cavin.otieno"}).json()
    client.post(f"/api/jobs/{job['id']}/observe", json={})
    actions = client.get(f"/api/jobs/{job['id']}/remediation").json()["actions"]
    assert actions

    answer = client.post(
        f"/api/jobs/{job['id']}/remediate",
        json={"action_id": actions[0]["id"], "approver": "cavin.otieno"},
    )

    assert answer.status_code == 200
    bound = [
        cluster
        for cluster in RecordingCluster.instances
        if cluster.settings is not None and cluster.settings.context == "kind-other"
    ]
    assert bound, "the cluster of the deployment was never reached"
    calls = [call for cluster in bound for call in cluster.executed]
    assert any("deployment/tour" in " ".join(call) for call in calls)
    default = [
        cluster
        for cluster in RecordingCluster.instances
        if cluster.settings is not None and cluster.settings.context != "kind-other"
    ]
    for cluster in default:
        assert not [
            call for call in cluster.executed if "deployment/tour" in " ".join(call)
        ], "the default cluster was changed"


def test_the_values_panel_says_that_the_cluster_could_not_be_read(tmp_path):
    """A cluster that cannot be read is not a secret that misses values."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.responses["/api/plans/plan1/secret"] = {
          body: {
            secret: "tour-values",
            namespace: "apps-tour",
            required: ["SUPABASE_URL"],
            present: [],
            absent: ["SUPABASE_URL"],
            reachable: false,
          },
        };
        await portal.loadSecret();
        console.log(JSON.stringify({
          note: globalThis.elements["secret-note"].textContent,
        }));
        """,
    )

    result = json.loads(output)
    assert "could not be read" in result["note"]
    assert "missing" not in result["note"]


def test_a_step_of_the_repository_without_a_command_offers_no_button(tmp_path):
    """The agent never makes a change in the source of an application."""
    output = _run(
        tmp_path,
        """
        portal.renderSuggestions([
          {
            id: "health_limiter",
            title: "serve the health route outside the rate limiter",
            kind: "repository",
            confidence: "medium",
            reason: "the probes share the budget",
          },
          {
            id: "declare:@supabase/supabase-js",
            title: "declare @supabase/supabase-js",
            kind: "repository",
            confidence: "high",
            reason: "the manifest does not declare it",
            command: "npm install @supabase/supabase-js --save",
          },
        ]);
        const cards = globalThis.elements["suggestion-list"].children;
        console.log(JSON.stringify({
          buttons: cards.map(function (card) {
            const button = card.querySelector(".card-action");
            return button ? button.textContent : "";
          }),
        }));
        """,
    )

    result = json.loads(output)
    assert result["buttons"] == ["", "Run the command"]

def test_the_operator_adds_a_value_the_detector_did_not_find(tmp_path):
    """A value the detector cannot see is named by the operator."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.responses["/api/plans/plan1/secret"] = {
          body: {
            secret: "tour-values",
            namespace: "apps-tour",
            required: ["SUPABASE_URL"],
            present: [],
            absent: ["SUPABASE_URL"],
            reachable: true,
          },
        };
        await portal.loadSecret();
        globalThis.elements["secret-add-button"].listeners.click[0]();
        const rows = globalThis.elements["secret-fields"].children;
        rows[0].children[1].value = "https://example.supabase.co";
        rows[1].children[0].value = "SENTRY_DSN";
        rows[1].children[1].value = "https://key@sentry.example.com/1";
        globalThis.elements["secret-approver"].value = "cavin.otieno";
        await globalThis.elements["secret-form"].listeners.submit[0]({
          preventDefault: function () {},
        });
        console.log(JSON.stringify({ calls: globalThis.calls }));
        """,
    )

    calls = json.loads(output)["calls"]
    posted = [call for call in calls if call["method"] == "POST"]
    assert posted[0]["url"] == "/api/plans/plan1/secret"
    assert posted[0]["body"]["values"] == {
        "SUPABASE_URL": "https://example.supabase.co",
        "SENTRY_DSN": "https://key@sentry.example.com/1",
    }
    assert posted[0]["body"]["approver"] == "cavin.otieno"
