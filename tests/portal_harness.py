"""The harness that runs the portal script outside a browser.

The portal is a plain script in the browser, so the tests read it with
node and a document that answers the questions the script asks. The
harness lives here so every portal test drives the same page.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

PORTAL_SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "deploy_agent"
    / "portal"
    / "app.js"
)

HARNESS = r"""const elements = {};
function makeElement(tag) {
  const element = {
    tagName: tag,
    value: "",
    className: "",
    disabled: false,
    hidden: false,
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
      // The tree knows its parent, so a row the operator removes can be
      // taken out of the page the way the browser takes it out.
      child.parentNode = element;
      return child;
    },
    removeChild: function (child) {
      const index = element.children.indexOf(child);
      if (index >= 0) {
        element.children.splice(index, 1);
        child.parentNode = null;
      }
      return child;
    },
    querySelectorAll: function (selector) {
      // The DOM searches the whole tree, so the harness does as well, or
      // a field that sits inside a label could not be addressed.
      const found = [];
      const matches = function (child) {
        if (selector.indexOf("[") >= 0) {
          // The groups of the fields of a path carry an attribute.
          const attribute = selector.replace(/[\[\]]/g, "");
          return child.getAttribute(attribute) !== null;
        }
        const name = selector.replace(".", "");
        if (name === "input") {
          return child.tagName === "input";
        }
        return child.className === name || child.className.indexOf(name) >= 0;
      };
      const walk = function (node) {
        (node.children || []).forEach(function (child) {
          if (matches(child)) {
            found.push(child);
          }
          walk(child);
        });
      };
      walk(element);
      return found;
    },
    querySelector: function (selector) {
      const found = element.querySelectorAll(selector);
      return found.length ? found[0] : null;
    },
    setAttribute: function (name, value) {
      element.attributes[name] = value;
    },
    getAttribute: function (name) {
      return element.attributes[name] === undefined ? null : element.attributes[name];
    },
    focus: function () {},
  };
  // The DOM removes the children of an element when its text is set, and
  // the harness has to answer the same way. A panel that the page has
  // already replaced must not leave its old rows behind, or a test
  // would read rows that are no longer on the page.
  element._text = "";
  Object.defineProperty(element, "textContent", {
    get: function () {
      if (element.children.length) {
        return element.children
          .map(function (child) {
            return child.textContent || "";
          })
          .join("");
      }
      return element._text;
    },
    set: function (value) {
      element._text = String(value);
      element.children.length = 0;
    },
  });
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
      if (!elements[id].elements.repo) {
        // The form carries the address of the repository, so the source
        // of a deployment is named.
        elements[id].elements.repo = { value: "https://github.com/team/app" };
      }
      if (!elements[id].elements.service) {
        // The form carries the fields of a deployment, so the script can
        // put the inputs of a deployment back in it.
        [
          "folder",
          "branch",
          "provider",
          "token",
          "service",
          "namespace",
          "port",
          "imageRepository",
          "registry",
          "host",
          "kubeconfig",
          "context",
          "workspaceRepo",
          "workspacePath",
          "sourceEndpoint",
          "registryEndpoint",
          "clusterEndpoint",
        ].forEach(function (name) {
          elements[id].elements[name] = { value: "" };
        });
      }
      if (!elements[id].children.length) {
        // The fields of the paths that are not chosen are hidden, so the
        // form holds the two groups of them and the group of the values
        // of the vault, which belongs to the cloud path alone.
        const local = makeElement("div");
        local.setAttribute("data-paths", "local cloud");
        const cloud = makeElement("div");
        cloud.setAttribute("data-paths", "cloud");
        const vault = makeElement("fieldset");
        vault.setAttribute("data-paths", "cloud");
        elements[id].children = [local, cloud, vault];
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
    // The body of a failure is read as text, and the portal reads the
    // package of the failure out of it.
    text: async function () {
      return response.text || JSON.stringify(response.body || {});
    },
  };
};
"""


def run_portal(tmp_path, body: str) -> str:
    """Run the portal script with a document that answers it."""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("node is not installed")
    harness_path = tmp_path / "harness.js"
    script = (
        HARNESS
        + "const portal = require(process.argv[2]);"
        + chr(10)
        + "(async function () {"
        + chr(10)
        + body
        + chr(10)
        + "})().catch(function (error) { console.error(error); process.exit(1); });"
        + chr(10)
    )
    harness_path.write_text(script, encoding="utf-8")

    result = subprocess.run(
        [node, str(harness_path), str(PORTAL_SCRIPT)],
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return result.stdout.strip()
