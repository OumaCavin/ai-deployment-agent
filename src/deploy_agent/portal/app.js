const state = {
  planId: null,
  jobId: null,
  changeTarget: "local",
  changeApplied: false,
  // The provider the form chose. The check of the repository fills it
  // with the provider that holds the address.
  provider: "",
  target: "",
  suggestions: [],
  secret: null,
  // Where the code of the deployment comes from: a repository, a folder
  // on this machine or a deployment the agent already made.
  source: "repository",
  // The deployments of the history, the newest first.
  deployments: [],
  // The branch of the published change, when there is one.
  branch: "",
  // The request of the plan of the page, so the header of the
  // deployment names it.
  planRequest: null,
  // The Azure identity of the workload, when it has been prepared.
  identity: null,
  // The states a deployment can be in, as the agent names them.
  stateLabels: {},
  // The values of the plan that live in Azure Key Vault.
  references: [],
  // The findings the plan of the page carries.
  planFindings: 0,
  // The tab that is open in each group of tabs.
  tabs: { history: "", work: "" },
  // How often the portal reads the job of a deployment that is under
  // way. A second is often enough to feel the run and rare enough to
  // leave the agent alone.
  pollMs: 1000,
};

const planForm = document.getElementById("plan-form");
const planOutput = document.getElementById("plan-output");
const planError = document.getElementById("plan-error");
const keyVaultFields = document.getElementById("key-vault-references");
const keyVaultAddButton = document.getElementById("key-vault-add-button");
const keyVaultNote = document.getElementById("key-vault-note");
const jobOutput = document.getElementById("job-output");
const jobRecord = document.getElementById("job-record");
const jobHeading = document.getElementById("job-heading");
const findingsOutput = document.getElementById("findings-output");
const remediationOutput = document.getElementById("remediation-output");
const approverInput = document.getElementById("approver");
const executeButton = document.getElementById("execute-button");
const observeButton = document.getElementById("observe-button");
const tokenInput = document.getElementById("portal-token");
const checkButton = document.getElementById("check-button");
const checkOutput = document.getElementById("check-output");
const promptsOutput = document.getElementById("prompts-output");
const deployNote = document.getElementById("deploy-note");
const suggestionButton = document.getElementById("suggestion-button");
const suggestionList = document.getElementById("suggestion-list");
const suggestionNote = document.getElementById("suggestion-note");
const changeApprover = document.getElementById("change-approver");
const changeModes = document.getElementById("change-modes");
const changeTarget = document.getElementById("change-target");
const changeOutput = document.getElementById("change-output");
const changeNote = document.getElementById("change-note");
const publishButton = document.getElementById("publish-button");
const secretForm = document.getElementById("secret-form");
const secretFields = document.getElementById("secret-fields");
const secretFile = document.getElementById("secret-file");
const secretApprover = document.getElementById("secret-approver");
const secretButton = document.getElementById("secret-button");
const addValueButton = document.getElementById("secret-add-button");
const secretNote = document.getElementById("secret-note");
const secretTemplateButton = document.getElementById("secret-template-button");
const secretTemplateLink = document.getElementById("secret-template-link");
const identityBox = document.getElementById("identity-box");
const identityApprover = document.getElementById("identity-approver");
const identityButton = document.getElementById("identity-button");
const identityNote = document.getElementById("identity-note");
const pathNote = document.getElementById("path-note");
const themeButton = document.getElementById("theme-button");
const promptText = document.getElementById("prompt-text");
const modelNote = document.getElementById("model-note");
const promptButton = document.getElementById("prompt-button");
const promptNote = document.getElementById("prompt-note");
const promptList = document.getElementById("prompt-list");
const deploymentsList = document.getElementById("deployments-list");
const deploymentsRefresh = document.getElementById("deployments-refresh");
const deploymentService = document.getElementById("deployment-service");
const deploymentTarget = document.getElementById("deployment-target");
const deploymentStatus = document.getElementById("deployment-status");
const sourceNote = document.getElementById("source-note");
const sourceRepository = document.getElementById("source-repository");
const sourceFolder = document.getElementById("source-folder");
const sourcePrevious = document.getElementById("source-previous");
const previousDeployment = document.getElementById("previous-deployment");
const previousButton = document.getElementById("previous-button");
const previousNote = document.getElementById("previous-note");
const environmentButton = document.getElementById("environment-button");
const environmentNote = document.getElementById("environment-note");
const issuesList = document.getElementById("issues-list");
const workbench = document.getElementById("workbench");
const workTitle = document.getElementById("work-title");

tokenInput.value = window.localStorage.getItem("portal-token") || "";
tokenInput.addEventListener("change", () => {
  window.localStorage.setItem("portal-token", tokenInput.value);
});

function headers(extra) {
  const result = Object.assign({}, extra || {});
  const token = tokenInput.value.trim();
  if (token) {
    result["Authorization"] = "Bearer " + token;
  }
  return result;
}

function failureFromBody(text) {
  // The agent answers a failure with a package: the kind of it, the
  // reason of it and what to do about it. The package travels with the
  // error, so the panel can show it as it came.
  try {
    const parsed = JSON.parse(text);
    if (parsed && parsed.error) {
      const error = new Error(
        parsed.detail || parsed.error.reason || "the agent could not finish"
      );
      error.failure = parsed.error;
      return error;
    }
    if (parsed && parsed.detail) {
      return new Error(String(parsed.detail));
    }
  } catch (error) {
    // The body is not JSON, so the text itself is the reason.
  }
  return new Error(text);
}

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: headers({ "Content-Type": "application/json" }),
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    throw failureFromBody(await response.text());
  }
  return response.json();
}

async function get(url) {
  const response = await fetch(url, { headers: headers() });
  if (!response.ok) {
    throw failureFromBody(await response.text());
  }
  return response.json();
}

// -- the vocabulary of the decisions ---------------------------------------

// The agent decides in a few ways, and every decision carries a
// colour: a thing that worked is green, a thing that is under way is
// amber, a thing that failed is red, a thing the agent proposes is
// blue, and a thing it does not know yet is grey. The reader sees the
// decision before the words of it.

function badge(text, decision) {
  const span = document.createElement("span");
  span.className = "badge " + (decision || "idle");
  span.textContent = text;
  return span;
}

function badgeRow(items) {
  // The decisions of one object stand in a row, so they are read
  // together and not one by one.
  const row = document.createElement("div");
  row.className = "badges";
  (items || []).forEach((item) => {
    if (item && item.text) {
      row.appendChild(badge(item.text, item.decision));
    }
  });
  return row;
}

function statusDecision(status) {
  const name = String(status || "").toLowerCase();
  if (name === "deployed" || name === "remediated" || name === "succeeded") {
    return "ok";
  }
  if (name === "failed" || name === "failure" || name === "error") {
    return "bad";
  }
  if (name === "running" || name === "pipeline_created" || name === "pending") {
    return "warn";
  }
  if (name === "planned" || name === "approved" || name === "created") {
    return "info";
  }
  return "idle";
}

function severityDecision(severity) {
  const name = String(severity || "").toLowerCase();
  if (name === "error" || name === "critical") {
    return "bad";
  }
  if (name === "warning" || name === "warn") {
    return "warn";
  }
  if (name === "info") {
    return "info";
  }
  return "idle";
}

function confidenceDecision(confidence) {
  // The confidence of a step is not good or bad, it is how sure the
  // agent is, so the colour says that.
  const name = String(confidence || "").toLowerCase();
  if (name === "high") {
    return "info";
  }
  if (name === "medium") {
    return "warn";
  }
  return "idle";
}

function riskDecision(risk) {
  const name = String(risk || "").toLowerCase();
  if (name === "low") {
    return "ok";
  }
  if (name === "medium") {
    return "warn";
  }
  if (name === "high") {
    return "bad";
  }
  return "idle";
}

function failureDecision(kind) {
  // The kind of a failure decides its colour: a refusal of the operator
  // is amber, a refusal of the configuration is blue, and a failure the
  // agent did not expect is red.
  const name = String(kind || "").toLowerCase();
  if (name === "validation" || name === "repository") {
    return "warn";
  }
  if (name === "configuration" || name === "approval") {
    return "info";
  }
  return "bad";
}

function progress(done, total, label, decision) {
  // The steps of a run are read as a line of progress, so the reader
  // sees how far the agent came and where it stopped.
  const wrap = document.createElement("div");
  wrap.className = "progress";
  const track = document.createElement("div");
  track.className = "progress-track";
  const fill = document.createElement("div");
  fill.className = "progress-fill " + (decision || "ok");
  const percent = total > 0 ? Math.round((done / total) * 100) : 0;
  fill.setAttribute("style", "width: " + percent + "%");
  track.appendChild(fill);
  const caption = document.createElement("span");
  caption.className = "progress-label";
  caption.textContent = label;
  wrap.appendChild(track);
  wrap.appendChild(caption);
  return wrap;
}

function eventList(events) {
  // Every step of a run is an event, and each one carries the colour of
  // its own outcome.
  const list = document.createElement("div");
  list.className = "events";
  (events || []).forEach((event) => {
    const row = document.createElement("div");
    row.className = "event";
    const dot = document.createElement("span");
    dot.className = "event-dot " + (event.decision || "idle");
    const text = document.createElement("span");
    text.className = "event-text";
    text.textContent = event.text;
    row.appendChild(dot);
    row.appendChild(text);
    if (event.command) {
      const command = document.createElement("span");
      command.className = "event-command";
      command.textContent = event.command;
      row.appendChild(command);
    }
    list.appendChild(row);
  });
  return list;
}

function errorCard(failure, title) {
  // A failure is packaged, so the reader knows what happened, what it
  // means and what to do about it, without reading a stack trace.
  const card = document.createElement("div");
  card.className = "card error-card " + (failure.decision || "bad");
  const head = document.createElement("div");
  head.className = "card-head";
  const heading = document.createElement("span");
  heading.className = "card-title";
  heading.textContent = failure.title || title || "The agent could not finish";
  head.appendChild(heading);
  if (failure.kind) {
    head.appendChild(badge(failure.kind, failure.decision || "bad"));
  }
  card.appendChild(head);
  if (failure.reason) {
    const reason = document.createElement("p");
    reason.className = "card-reason";
    reason.textContent = failure.reason;
    card.appendChild(reason);
  }
  if (failure.hint) {
    const hint = document.createElement("div");
    hint.className = "hint";
    const label = document.createElement("span");
    label.className = "hint-title";
    label.textContent = "What to do";
    const text = document.createElement("p");
    text.className = "hint-text";
    text.textContent = failure.hint;
    hint.appendChild(label);
    hint.appendChild(text);
    card.appendChild(hint);
  }
  if (failure.detail) {
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = "The detail";
    const pre = document.createElement("pre");
    pre.className = "card-command";
    pre.textContent = failure.detail;
    details.appendChild(summary);
    details.appendChild(pre);
    card.appendChild(details);
  }
  return card;
}

function failureOf(error, title) {
  // The agent answers a failure with a package. An answer that carries
  // no package is still shown, so a reason is never lost.
  const packaged = error && error.failure ? error.failure : null;
  if (packaged) {
    return {
      kind: packaged.kind || "failure",
      title: packaged.title || title,
      reason: packaged.reason || (error && error.message) || "",
      hint: packaged.hint || "",
      detail: packaged.detail || "",
      decision: failureDecision(packaged.kind),
    };
  }
  return {
    kind: "failure",
    title: title,
    reason: (error && error.message) || "the agent could not finish",
    hint: "",
    detail: "",
    decision: "bad",
  };
}

function showFailure(container, error, title) {
  // A failure is shown where the thing that failed would have been, so
  // the reader finds it without looking for it.
  if (!container) {
    return;
  }
  container.textContent = "";
  container.appendChild(errorCard(failureOf(error, title), title));
}

// The theme of the page. The dark one is the default, the reader may
// choose the light one, and the choice is kept in the browser so the
// page opens in the colours it was left in.
function storedTheme() {
  try {
    return window.localStorage.getItem("portal-theme") || "";
  } catch (error) {
    return "";
  }
}

function chosenTheme() {
  // The choice of the reader. It is the answer when the page carries no
  // theme of its own, and the dark one when there is no choice.
  return storedTheme() === "light" ? "light" : "dark";
}

function currentTheme() {
  const root = document.documentElement;
  const applied =
    root && root.getAttribute ? root.getAttribute("data-theme") : "";
  if (applied === "light" || applied === "dark") {
    return applied;
  }
  return chosenTheme();
}

function syncTheme() {
  // The choice of the reader is applied to the page. The page never
  // decides the theme on its own, so the two never fight.
  const theme = chosenTheme();
  const root = document.documentElement;
  if (root && root.setAttribute) {
    root.setAttribute("data-theme", theme);
  }
  if (themeButton) {
    themeButton.textContent = theme === "light" ? "Dark theme" : "Light theme";
  }
  return theme;
}

function setTheme(theme) {
  const chosen = theme === "light" ? "light" : "dark";
  try {
    window.localStorage.setItem("portal-theme", chosen);
  } catch (error) {
    // The browser refuses the storage, and the theme is applied anyway.
  }
  return syncTheme();
}

function value(form, name) {
  const element = form && form.elements ? form.elements[name] : undefined;
  return element ? element.value : "";
}

// What each path does. The path is the first choice of the deployment,
// and it decides which fields the form carries: the pipeline of the
// cloud path is of no use to a machine, and the kubeconfig of a cluster
// is of no use to a machine either.
const PATH_NOTES = {
  cloud:
    "the cloud path builds the image in Azure DevOps, pushes it to the" +
    " registry of the pipeline and applies the manifests to the cluster of" +
    " the pipeline.",
  local:
    "the local path builds the image on this machine, pushes it to the local" +
    " registry and applies the manifests to the kind cluster of this machine.",
  vm:
    "the machine path builds the image in the pipeline and runs the container" +
    " on a machine over ssh, so the machine pulls the image the pipeline" +
    " pushed.",
};

function applyPath() {
  // The fields of the other paths are not shown and not sent, so a plan
  // carries the coordinates of its own path and none of the others.
  const path = value(planForm, "target") || "cloud";
  if (planForm && planForm.querySelectorAll) {
    const groups = planForm.querySelectorAll("[data-paths]");
    Array.prototype.forEach.call(groups, (group) => {
      const paths = (group.getAttribute("data-paths") || "").split(/\s+/);
      group.hidden = paths.indexOf(path) < 0;
    });
  }
  if (pathNote) {
    pathNote.textContent = PATH_NOTES[path] || "";
  }
  return path;
}

// The source of a deployment is the first choice, and it decides what
// the form asks for. A repository is checked before a plan is built, a
// folder on this machine is read directly, and a deployment the agent
// already made brings its own inputs.
const SOURCE_NOTES = {
  repository:
    "the agent reads the repository, detects the stack and writes the" +
    " Dockerfile, the manifests and the pipeline of the deployment.",
  folder:
    "the agent reads the folder on this machine, so the deployment needs" +
    " no credential and it has no branch to publish to.",
  previous:
    "the inputs of a deployment the agent already made are used again, so" +
    " the same place is reached with one click.",
};

function applySource() {
  const source = state.source || "repository";
  ["repository", "folder", "previous"].forEach((name) => {
    const group = document.getElementById("source-" + name + "-fields");
    if (group) {
      group.hidden = name !== source;
    }
    const button = document.getElementById("source-" + name);
    if (button) {
      button.className = name === source ? "source chosen" : "source";
    }
  });
  if (sourceNote) {
    sourceNote.textContent = SOURCE_NOTES[source] || "";
  }
  return source;
}

// The tabs of the page. A tab appears when the panel behind it has
// content, so the reader never meets an empty slot, and a tab bar with a
// single tab is not shown at all.
const TAB_GROUPS = {
  history: [
    { tab: "history-tab-deployments", view: "history-view-deployments" },
    { tab: "history-tab-issues", view: "history-view-issues" },
  ],
  work: [
    { tab: "work-tab-plan", view: "work-view-plan" },
    { tab: "work-tab-next", view: "work-view-next" },
    { tab: "work-tab-values", view: "work-view-values" },
    { tab: "work-tab-findings", view: "work-view-findings" },
    { tab: "work-tab-changes", view: "work-view-changes" },
  ],
};

function viewReady(viewId) {
  const view = document.getElementById(viewId);
  if (!view || !view.getAttribute) {
    return false;
  }
  return view.getAttribute("data-ready") === "true";
}

function markReady(viewId, ready) {
  const view = document.getElementById(viewId);
  if (view && view.setAttribute) {
    view.setAttribute("data-ready", ready ? "true" : "false");
  }
  return ready;
}

function selectTab(group, chosen) {
  const entries = TAB_GROUPS[group] || [];
  const ready = entries.filter((entry) => viewReady(entry.view));
  let target = chosen || "";
  if (!ready.some((entry) => entry.tab === target)) {
    target = ready.length ? ready[0].tab : "";
  }
  entries.forEach((entry) => {
    const tab = document.getElementById(entry.tab);
    const view = document.getElementById(entry.view);
    const has = viewReady(entry.view);
    if (tab) {
      tab.hidden = !has;
      tab.className = entry.tab === target ? "tab selected" : "tab";
      if (tab.setAttribute) {
        tab.setAttribute(
          "aria-selected",
          has && entry.tab === target ? "true" : "false"
        );
      }
    }
    if (view) {
      view.hidden = !has || entry.tab !== target;
    }
  });
  const bar = document.getElementById(group + "-tabs");
  if (bar) {
    bar.hidden = ready.length < 2;
  }
  state.tabs[group] = target;
  return target;
}

function bindTabs(group) {
  const entries = TAB_GROUPS[group] || [];
  entries.forEach((entry) => {
    const tab = document.getElementById(entry.tab);
    if (!tab) {
      return;
    }
    tab.addEventListener("click", () => {
      selectTab(group, entry.tab);
    });
    tab.addEventListener("keydown", (event) => {
      const key = event.key;
      if (key !== "ArrowRight" && key !== "ArrowLeft") {
        return;
      }
      const shown = entries.filter((item) => {
        const element = document.getElementById(item.tab);
        return element && element.hidden === false;
      });
      const index = shown.findIndex((item) => item.tab === entry.tab);
      if (index < 0 || !shown.length) {
        return;
      }
      const step = key === "ArrowRight" ? 1 : shown.length - 1;
      const next = shown[(index + step) % shown.length];
      selectTab(group, next.tab);
      const element = document.getElementById(next.tab);
      if (element && element.focus) {
        element.focus();
      }
    });
  });
}

function showWorkbench() {
  // The deployment of the page appears with its plan, and it names
  // itself, so the reader knows which deployment the tabs belong to.
  if (!workbench) {
    return;
  }
  workbench.hidden = !state.planId;
  if (workTitle && state.planRequest) {
    const request = state.planRequest;
    const parts = [];
    if (request.service_name) {
      parts.push(request.service_name);
    }
    if (request.target) {
      parts.push(request.target);
    }
    if (request.namespace) {
      parts.push(request.namespace);
    }
    if (request.environment) {
      parts.push(request.environment);
    }
    workTitle.textContent = parts.join(" \u00b7 ");
  }
}

function setValue(name, text) {
  const element = planForm && planForm.elements ? planForm.elements[name] : undefined;
  if (element) {
    element.value = text === undefined || text === null ? "" : String(text);
  }
  return element;
}

function filterValue(id) {
  const element = document.getElementById(id);
  return element ? (element.value || "").trim() : "";
}

function statusLabel(status) {
  // The state of a deployment is named the way the agent names it, so
  // the history and the plan of a deployment read the same. The names
  // come from the agent, so the panel and the filter cannot disagree.
  const name = String(status || "");
  const labels = state.stateLabels || {};
  if (labels[name]) {
    return labels[name];
  }
  if (status === "deployed") {
    return "deployed";
  }
  if (status === "failed") {
    return "failed";
  }
  if (status === "remediated") {
    return "remediated";
  }
  if (status === "running") {
    return "running";
  }
  if (status === "pipeline_created") {
    return "the pipeline runs";
  }
  if (status === "approved") {
    return "approved";
  }
  return status || "planned";
}

function describeDeployment(record) {
  const lines = [];
  lines.push("id         : " + record.id);
  lines.push("plan       : " + record.plan_id);
  lines.push("namespace  : " + record.namespace);
  lines.push(
    "build      : " + (record.build_status || "none") + " / " + (record.build_result || "none")
  );
  if (record.image) {
    lines.push("image      : " + record.image);
  }
  if (record.commit_sha) {
    lines.push(
      "commit     : " + record.commit_sha +
        (record.commit_subject ? " " + record.commit_subject : "")
    );
  }
  lines.push("created    : " + record.created_at);
  lines.push("updated    : " + record.updated_at);
  if ((record.events || []).length) {
    lines.push("");
    lines.push("events:");
    record.events.forEach((event) => {
      lines.push("  " + event);
    });
  }
  if ((record.findings || []).length) {
    lines.push("");
    lines.push("findings:");
    record.findings.forEach((finding) => {
      lines.push("  " + finding.signature + ": " + finding.summary);
    });
  }
  return lines.join("\n");
}

function deploymentCard(record) {
  const card = document.createElement("div");
  card.className = "card deployment";

  const head = document.createElement("div");
  head.className = "card-head";
  const title = document.createElement("span");
  title.className = "card-title";
  title.textContent = record.service || "(unnamed service)";
  const badge = document.createElement("span");
  badge.className = "badge " + statusDecision(record.status);
  badge.textContent = statusLabel(record.status);
  head.appendChild(title);
  head.appendChild(badge);
  card.appendChild(head);

  const facts = document.createElement("p");
  facts.className = "card-reason";
  const lines = [];
  lines.push("path: " + record.target);
  if (record.environment) {
    lines.push("environment: " + record.environment);
  }
  if (record.branch) {
    lines.push("branch: " + record.branch);
  }
  if (record.commit_sha) {
    lines.push(
      "commit: " + record.commit_sha +
        (record.commit_subject ? " " + record.commit_subject : "")
    );
  }
  if (record.approver) {
    lines.push("approved by: " + record.approver);
  }
  lines.push("took " + Math.round(record.duration_seconds || 0) + "s");
  if (record.live_url) {
    lines.push(
      record.live_url_verified
        ? "address answers: " + record.live_url
        : "address does not answer yet: " + record.live_url
    );
  }
  if (record.error) {
    lines.push("reason: " + record.error);
  }
  facts.textContent = lines.join("\n");
  card.appendChild(facts);

  const actions = document.createElement("div");
  actions.className = "actions";

  const details = document.createElement("button");
  details.type = "button";
  details.className = "card-action";
  details.textContent = "Details";
  const output = document.createElement("pre");
  output.className = "card-command";
  output.hidden = true;
  output.textContent = describeDeployment(record);
  details.addEventListener("click", () => {
    output.hidden = !output.hidden;
    details.textContent = output.hidden ? "Details" : "Hide the details";
  });
  actions.appendChild(details);

  const again = document.createElement("button");
  again.type = "button";
  again.className = "card-action";
  again.textContent = "Deploy again";
  again.addEventListener("click", () => {
    prefillFromDeployment(record);
  });
  actions.appendChild(again);

  card.appendChild(actions);
  card.appendChild(output);
  return card;
}

function renderDeployments(records) {
  if (!deploymentsList) {
    return;
  }
  deploymentsList.textContent = "";
  state.deployments = records || [];
  if (!state.deployments.length) {
    const empty = document.createElement("p");
    empty.className = "card-kind";
    const filters = activeFilters();
    empty.textContent = filters.length
      ? "no deployment matches " + filters.join(" and ")
      : "the agent has no deployment yet";
    deploymentsList.appendChild(empty);
    return;
  }
  state.deployments.forEach((record) => {
    deploymentsList.appendChild(deploymentCard(record));
  });
}

function activeFilters() {
  // The filters that are in force, so a panel that shows nothing says
  // what it looked for instead of looking empty.
  const parts = [];
  const service = filterValue("deployment-service");
  const target = filterValue("deployment-target");
  const status = filterValue("deployment-status");
  if (service) {
    parts.push("the service " + service);
  }
  if (target) {
    parts.push("the " + target + " path");
  }
  if (status) {
    parts.push("the state " + (statusLabel(status) || status));
  }
  return parts;
}

function fillServiceFilter(records) {
  if (!deploymentService) {
    return;
  }
  const services = [];
  (records || []).forEach((record) => {
    const name = record.service || "";
    if (name && services.indexOf(name) < 0) {
      services.push(name);
    }
  });
  services.sort();
  const chosen = deploymentService.value || "";
  deploymentService.textContent = "";
  const every = document.createElement("option");
  every.value = "";
  every.textContent = "every service";
  deploymentService.appendChild(every);
  services.forEach((name) => {
    const option = document.createElement("option");
    option.value = name;
    option.textContent = name;
    deploymentService.appendChild(option);
  });
  deploymentService.value = chosen;
}

async function loadDeployments() {
  const query = [];
  const service = filterValue("deployment-service");
  const target = filterValue("deployment-target");
  const status = filterValue("deployment-status");
  if (service) {
    query.push("service=" + encodeURIComponent(service));
  }
  if (target) {
    query.push("target=" + encodeURIComponent(target));
  }
  if (status) {
    query.push("status=" + encodeURIComponent(status));
  }
  const url = "/api/deployments" + (query.length ? "?" + query.join("&") : "");
  try {
    const result = await get(url);
    renderDeployments(result.deployments || []);
    fillServiceFilter(result.deployments || []);
  } catch (error) {
    if (deploymentsList) {
      deploymentsList.textContent =
        "the deployments could not be read: " + error.message;
    }
  }
}

function fillPreviousDeployments(records) {
  if (!previousDeployment) {
    return;
  }
  const chosen = previousDeployment.value || "";
  previousDeployment.textContent = "";
  (records || []).forEach((record) => {
    const option = document.createElement("option");
    option.value = record.id;
    const environment = record.environment ? " (" + record.environment + ")" : "";
    option.textContent =
      record.id + "  " + (record.service || "") + "  " + record.status + environment;
    previousDeployment.appendChild(option);
  });
  if (chosen) {
    previousDeployment.value = chosen;
  }
}

function prefillFromDeployment(record) {
  // The inputs of the deployment are put back in the form, so the same
  // deployment is one click away.
  const inputs = record.inputs || {};
  const repository = inputs.repository || "";
  const folder = inputs.provider === "local" || repository.startsWith("/");
  state.source = folder ? "folder" : "repository";
  state.provider = inputs.provider || "";
  setValue("repo", repository);
  setValue("provider", inputs.provider || "auto");
  setValue("branch", inputs.branch || "");
  setValue("folder", repository);
  setValue("service", inputs.service_name || record.service || "");
  setValue("namespace", inputs.namespace || record.namespace || "");
  setValue("target", inputs.target || record.target || "cloud");
  setValue("port", inputs.container_port || "");
  setValue("imageRepository", inputs.image_repository || "");
  setValue("registry", inputs.image_registry || "");
  setValue("host", inputs.live_url_host || "");
  setValue("changeTarget", inputs.repository_change_target || "");
  setValue("workspacePath", inputs.workspace_path || "");
  applySource();
  applyPath();
  if (previousNote) {
    previousNote.textContent =
      "the inputs of the deployment " + record.id +
      " are in the form. Press Generate plan.";
  }
  if (planForm && planForm.scrollIntoView) {
    planForm.scrollIntoView();
  }
  return record;
}

function issueCard(service, issue) {
  const card = document.createElement("div");
  card.className = "card";
  const head = document.createElement("div");
  head.className = "card-head";
  const title = document.createElement("span");
  title.className = "card-title";
  title.textContent = service.service + ": " + issue.signature;
  const badge = document.createElement("span");
  badge.className = "badge " + (issue.repeated ? "bad" : "warn");
  badge.textContent = issue.count + "x";
  head.appendChild(title);
  head.appendChild(badge);
  card.appendChild(head);
  const reason = document.createElement("p");
  reason.className = "card-reason";
  reason.textContent = issue.summary || "";
  card.appendChild(reason);
  const kind = document.createElement("p");
  kind.className = "card-kind";
  kind.textContent =
    issue.fix_scope === "repository"
      ? "the change lives in the repository of the application"
      : "the change lives on the cluster";
  card.appendChild(kind);
  const advice = document.createElement("p");
  advice.className = "card-reason";
  advice.textContent = issue.recommendation || "";
  card.appendChild(advice);
  return card;
}

function renderIssues(services) {
  if (!issuesList) {
    return;
  }
  issuesList.textContent = "";
  let shown = 0;
  (services || []).forEach((service) => {
    (service.issues || []).forEach((issue) => {
      shown += 1;
      issuesList.appendChild(issueCard(service, issue));
    });
  });
  if (!shown) {
    const empty = document.createElement("p");
    empty.className = "card-kind";
    empty.textContent = "no service has an open finding";
    issuesList.appendChild(empty);
  }
  // The issues are a view of the history, and they appear when a
  // service has a finding.
  markReady("history-view-issues", shown > 0);
  const tab = document.getElementById("history-tab-issues");
  if (tab) {
    tab.textContent = shown ? "Issues (" + shown + ")" : "Issues";
  }
  selectTab("history", state.tabs.history);
}

async function loadIssues() {
  try {
    const result = await get("/api/services");
    renderIssues(result.services || []);
  } catch (error) {
    if (issuesList) {
      issuesList.textContent = "the issues could not be read: " + error.message;
    }
  }
}

async function deployEnvironment() {
  if (!state.planId || !state.branch) {
    if (environmentNote) {
      environmentNote.textContent =
        "publish the change to a branch of the repository first";
    }
    return;
  }
  const approver = approverInput.value.trim();
  if (!approver) {
    if (environmentNote) {
      environmentNote.textContent =
        "the approver name is required: it names the person who approved the" +
        " deployment of the environment";
    }
    return;
  }
  if (environmentNote) {
    environmentNote.textContent = "the plan of the environment is built...";
  }
  try {
    const plan = await post("/api/plans/" + state.planId + "/environment", {
      branch: state.branch,
      repository_token: value(planForm, "token"),
    });
    // The deployment of the environment names the plan it deploys, so it
    // does not take the plan of the page.
    const job = await post("/api/jobs", {
      approver: approver,
      plan_id: plan.id,
    });
    state.jobId = job.id;
    // The deployment runs in the background, so the observation waits
    // for it.
    observeButton.disabled = jobIsRunning(job);
    showJob(job);
    resetObservation();
    if (environmentNote) {
      environmentNote.textContent =
        "the deployment of the environment " + plan.request.environment +
        " started; it goes to the namespace " + plan.request.namespace + ".";
    }
    await loadDeployments();
    if (jobIsRunning(job)) {
      watchJob(job.id);
    }
  } catch (error) {
    if (environmentNote) {
      environmentNote.textContent =
        "the environment was not deployed: " + error.message;
    }
  }
}

function instructionTexts() {
  const text = promptText ? (promptText.value || "").trim() : "";
  return text ? [text] : [];
}

function showInstructions(list) {
  const items = list || [];
  if (!promptList) {
    return;
  }
  if (!items.length) {
    promptList.textContent = "This deployment adds no instruction of its own.";
    return;
  }
  promptList.textContent = items.map((text) => "- " + text).join("\n");
}

function describeJob(job) {
  const lines = [];
  const extra = job.extra || {};
  if (job.status === "pipeline_created") {
    lines.push("the pipeline was created and the run is in progress");
    lines.push("");
    lines.push("press Observe cluster to wait for the run and read the workload");
    lines.push("");
  }
  if (job.live_url) {
    const live = extra.live_url_verified === true;
    lines.push(
      live
        ? "the application answers at " + job.live_url
        : "the application was deployed at " + job.live_url + ", but it does not answer yet"
    );
    lines.push("");
  }
  if (extra.guidance) {
    // The model reviews the plan against the rules of the agent. Its
    // answer is advisory and changes nothing that was deployed.
    lines.push("the advisory model reviewed the plan:");
    lines.push("");
    lines.push(extra.guidance);
    lines.push("");
  } else if (extra.guidance_note) {
    // The plan was not reviewed, and the record says why. A reader has
    // to know whether the model was silent or switched off.
    lines.push("the plan was not reviewed: " + extra.guidance_note);
    lines.push("");
  }
  if (extra.mode === "local") {
    const failures = extra.failures || [];
    const failed = job.status === "failed" || failures.length > 0;
    // The panel says what happened. A deployment that failed is never
    // described as a workload that was deployed.
    lines.push(
      failed
        ? "the deployment failed on the local cluster"
        : "the workload was deployed on the local cluster"
    );
    lines.push("");
    if (failed) {
      // The reasons come first, because they are what the reader needs.
      lines.push("the reasons:");
      lines.push("");
      failures.forEach((failure) => {
        lines.push("  " + failure);
      });
      lines.push("");
    }
    lines.push("  image      : " + extra.image);
    lines.push("  namespace  : " + extra.namespace);
    lines.push("  cluster    : " + extra.cluster);
    lines.push("");
    if (failed) {
      lines.push("fix the reasons above and deploy again; the application answers");
      lines.push("at http://localhost:" + extra.port + " once the rollout is ready.");
    } else if (!job.live_url) {
      lines.push("Reach it with a port forward:");
      lines.push("");
      lines.push("  " + extra.port_forward);
      lines.push("  then open http://localhost:" + extra.port);
    }
    lines.push("");
  }
  return lines.join("\n");
}

function findingCard(finding) {
  // A finding is a card: its signature, the colour of its severity and
  // what the agent knows about it.
  const card = document.createElement("div");
  card.className = "card";
  const head = document.createElement("div");
  head.className = "card-head";
  const title = document.createElement("span");
  title.className = "card-title";
  title.textContent = finding.signature;
  head.appendChild(title);
  head.appendChild(
    badge(finding.severity || "error", severityDecision(finding.severity))
  );
  card.appendChild(head);
  const summary = document.createElement("p");
  summary.className = "card-reason";
  summary.textContent = finding.summary || "";
  card.appendChild(summary);
  (finding.evidence || []).forEach((line) => {
    const evidence = document.createElement("p");
    evidence.className = "card-reason";
    evidence.textContent = "evidence: " + line;
    card.appendChild(evidence);
  });
  (finding.proposed_actions || []).forEach((action) => {
    const proposed = document.createElement("p");
    proposed.className = "card-reason";
    proposed.textContent = "action: " + action;
    card.appendChild(proposed);
  });
  if (finding.fix_scope === "repository") {
    const scope = document.createElement("p");
    scope.className = "card-kind";
    scope.textContent =
      "the fix lives in the repository, so no change on the cluster fixes it";
    card.appendChild(scope);
  }
  return card;
}

function actionCard(action) {
  // An action is a card: the kind of it, the risk it carries and the
  // command that would run it.
  const card = document.createElement("div");
  card.className = "card";
  const head = document.createElement("div");
  head.className = "card-head";
  const title = document.createElement("span");
  title.className = "card-title";
  title.textContent = action.kind;
  head.appendChild(title);
  head.appendChild(
    badge((action.risk || "unknown") + " risk", riskDecision(action.risk))
  );
  card.appendChild(head);
  const description = document.createElement("p");
  description.className = "card-reason";
  description.textContent = action.description || "";
  card.appendChild(description);
  if (action.command) {
    const command = document.createElement("pre");
    command.className = "card-command";
    command.textContent = action.command;
    card.appendChild(command);
  }
  return card;
}

function renderFindings(container, findings, note) {
  // The findings are cards, so the severity of each one is a colour and
  // not a word in a wall of text.
  if (!container) {
    return;
  }
  container.textContent = "";
  const items = findings || [];
  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "card-kind";
    // The note says what the observation read and how it fits the
    // deployment, so a failure above and a quiet observation below are
    // not read as a contradiction.
    empty.textContent =
      note ||
      "The observation named no finding: nothing in the state, the events or" +
        " the logs of the workload says what went wrong.";
    container.appendChild(empty);
    return;
  }
  const list = document.createElement("div");
  list.className = "cards";
  items.forEach((finding) => {
    list.appendChild(findingCard(finding));
  });
  container.appendChild(list);
}

function renderActions(container, actions, note) {
  // The actions are cards as well, so the risk of each one is a colour.
  if (!container) {
    return;
  }
  container.textContent = "";
  if (note) {
    const line = document.createElement("p");
    line.className = "card-kind";
    line.textContent = note;
    container.appendChild(line);
  }
  const items = actions || [];
  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "card-kind";
    empty.textContent = "The agent proposes no action: there is nothing to fix.";
    container.appendChild(empty);
    return;
  }
  const list = document.createElement("div");
  list.className = "cards";
  items.forEach((action) => {
    list.appendChild(actionCard(action));
  });
  container.appendChild(list);
}

function describeFindings(findings) {
  // A finding is read as a finding, not as a line of JSON. The list is
  // empty when the workload behaves as it should, and an empty list is
  // said so instead of being printed.
  const items = findings || [];
  if (!items.length) {
    return "The observation found no finding: the workload behaves as it should.";
  }
  const lines = [];
  items.forEach((finding, index) => {
    lines.push((index + 1) + ". " + finding.signature + " (" + finding.severity + ")");
    lines.push("   " + finding.summary);
    (finding.evidence || []).forEach((line) => {
      lines.push("   evidence: " + line);
    });
    (finding.proposed_actions || []).forEach((action) => {
      lines.push("   action: " + action);
    });
    if (finding.fix_scope === "repository") {
      lines.push(
        "   the fix lives in the repository, so no change on the cluster fixes it"
      );
    }
    lines.push("");
  });
  return lines.join("\n");
}

function describeActions(actions) {
  // The actions are read as actions, so the reader sees what the agent
  // would do and waits for the approval that carries it out.
  const items = actions || [];
  if (!items.length) {
    return "The agent proposes no action: there is nothing to fix.";
  }
  const lines = [];
  items.forEach((action, index) => {
    lines.push(
      (index + 1) + ". " + action.kind + " (" + action.risk + "): " + action.description
    );
    lines.push("   " + action.command);
  });
  return lines.join("\n");
}

function jobEvents(job) {
  // The events of a deployment are its steps, and each one carries the
  // colour of its own outcome.
  const extra = job.extra || {};
  const steps = extra.steps || [];
  if (steps.length) {
    return steps.map((step) => ({
      text: step.purpose,
      command: step.command,
      decision: step.returncode === 0 ? "ok" : "bad",
    }));
  }
  return (job.events || []).map((event) => ({
    text: event,
    decision: statusDecision(job.status),
  }));
}

function jobCard(job) {
  // The result of a deployment is a package: the state of it, the
  // progress of the steps, and the reading of it.
  const extra = job.extra || {};
  const card = document.createElement("div");
  card.className = "card";
  const decisions = [
    { text: statusLabel(job.status), decision: statusDecision(job.status) },
  ];
  if (job.live_url) {
    const answered = extra.live_url_verified === true;
    decisions.push({
      text: answered ? "the address answers" : "the address does not answer yet",
      decision: answered ? "ok" : "warn",
    });
  }
  const failures = extra.failures || [];
  if (failures.length) {
    decisions.push({
      text:
        failures.length + (failures.length === 1 ? " failed step" : " failed steps"),
      decision: "bad",
    });
  }
  card.appendChild(badgeRow(decisions));

  const reading = document.createElement("pre");
  reading.className = "output";
  reading.textContent = describeJob(job);
  card.appendChild(reading);

  const steps = extra.steps || [];
  if (steps.length) {
    // The steps that ran are known, so the progress of the deployment
    // is a line the reader can see.
    const done = steps.filter((step) => step.returncode === 0).length;
    card.appendChild(
      progress(
        done,
        steps.length,
        done + " of " + steps.length + " steps succeeded",
        failures.length ? "bad" : "ok"
      )
    );
  }
  const events = jobEvents(job);
  if (events.length) {
    card.appendChild(eventList(events));
  }
  return card;
}

function jobIsRunning(job) {
  // A deployment under way is a running one, and a deployment of the
  // cloud path is running while its pipeline runs.
  const status = (job && job.status) || "";
  return status === "running" || status === "pipeline_created";
}

function elapsedText(milliseconds) {
  // The time a deployment takes is read the way a build reads it: in
  // seconds, and in minutes and seconds when it takes longer.
  const total = Math.max(0, Math.round((milliseconds || 0) / 1000));
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  if (minutes) {
    return minutes + "m " + seconds + "s";
  }
  return seconds + "s";
}

function phaseDuration(phase) {
  // A phase that is over shows how long it took, and a phase that is
  // under way shows how long it has been running. The agent carries
  // both, so the clock of the browser never has to be right.
  const state = phase.state || "pending";
  if (state === "pending") {
    return "";
  }
  return elapsedText(phase.duration_ms || 0);
}

function phaseMark(state) {
  // The mark of a phase is the colour of the decision it is: a check
  // when it worked, a cross when it did not, and a spinner while it
  // runs.
  if (state === "done") {
    return "✓";
  }
  if (state === "failed") {
    return "✕";
  }
  return "";
}

function renderProgress(job) {
  // The progress of a deployment is drawn the way a build is drawn: the
  // state of it and the time it takes in the head, the phases of the
  // run under it, and the log of it at the bottom.
  const extra = job.extra || {};
  const progress = extra.progress || {};
  const phases = progress.phases || [];
  const live = document.createElement("div");
  live.className = "live";

  const head = document.createElement("div");
  head.className = "live-head";
  const mark = document.createElement("span");
  mark.className =
    "live-mark " +
    (jobIsRunning(job) ? "spin" : job.status === "failed" ? "bad" : "ok");
  if (!jobIsRunning(job)) {
    mark.textContent = job.status === "failed" ? "✕" : "✓";
  }
  head.appendChild(mark);
  const title = document.createElement("span");
  title.className = "live-title";
  title.textContent = "Deployment #" + String(job.id || "").slice(0, 8);
  head.appendChild(title);
  const elapsed = document.createElement("span");
  elapsed.className = "live-elapsed";
  elapsed.textContent = elapsedText(progress.elapsed_ms || 0);
  head.appendChild(elapsed);
  live.appendChild(head);

  const subject = document.createElement("div");
  subject.className = "live-subject";
  const service = extra.service || "the workload";
  const path =
    extra.target === "local"
      ? "the local cluster"
      : extra.target === "vm"
      ? "the machine"
      : "the pipeline of the cloud path";
  subject.textContent = service + " on " + path;
  live.appendChild(subject);

  const strip = document.createElement("div");
  strip.className = "phase-strip";
  phases.forEach((phase) => {
    const segment = document.createElement("div");
    segment.className = "phase " + (phase.state || "pending");
    // The segment of a phase that takes long is wide, so the strip
    // shows where the time of the run went.
    const weight = Math.max(0, Math.round((phase.duration_ms || 0) / 1000));
    segment.setAttribute("style", "flex-grow: " + weight + ";");
    const line = document.createElement("div");
    line.className = "phase-line";
    const name = document.createElement("span");
    name.className = "phase-name";
    name.textContent = phase.name || "";
    // The name of a phase may be longer than its segment, so the whole
    // of it is there for the reader who asks for it.
    name.setAttribute("title", phase.name || "");
    line.appendChild(name);
    const duration = document.createElement("span");
    duration.className = "phase-time";
    duration.textContent = phaseDuration(phase);
    line.appendChild(duration);
    const phaseMarkElement = document.createElement("span");
    phaseMarkElement.className = "phase-mark " + (phase.state || "pending");
    phaseMarkElement.textContent = phaseMark(phase.state);
    line.appendChild(phaseMarkElement);
    segment.appendChild(line);
    const clock = document.createElement("div");
    clock.className = "phase-clock";
    clock.textContent = phase.clock || "";
    segment.appendChild(clock);
    strip.appendChild(segment);
  });
  live.appendChild(strip);

  const log = document.createElement("div");
  log.className = "live-log";
  (progress.log || []).forEach((entry) => {
    const row = document.createElement("div");
    // The level of a line is named with its own prefix, so it never
    // borrows the class of another part of the portal.
    row.className = "log-line log-" + (entry.level || "info");
    const clock = document.createElement("span");
    clock.className = "log-clock";
    clock.textContent = entry.clock || "";
    row.appendChild(clock);
    const text = document.createElement("span");
    text.className = "log-text";
    text.textContent = entry.text || "";
    row.appendChild(text);
    log.appendChild(row);
  });
  live.appendChild(log);
  return live;
}

function showJob(job) {
  // The result of the deployment belongs to the panel that holds the
  // button that started it, so it stays there. A deployment that is
  // under way shows its progress, and the result comes when it is over.
  jobOutput.textContent = "";
  jobRecord.textContent = JSON.stringify(job, null, 2);
  if (jobIsRunning(job)) {
    jobHeading.textContent = "The deployment in progress";
    jobOutput.appendChild(renderProgress(job));
    return;
  }
  jobHeading.textContent = "The result of the deployment";
  jobOutput.appendChild(jobCard(job));
}

function sleep(milliseconds) {
  return new Promise(function (resolve) {
    setTimeout(resolve, milliseconds);
  });
}

async function watchJob(jobId) {
  // The deployment is watched while it runs: the job is read again and
  // again, and the panel shows the phases and the log of the run.
  while (state.jobId === jobId) {
    await sleep(state.pollMs);
    let job;
    try {
      job = await get("/api/jobs/" + jobId);
    } catch (error) {
      showFailure(jobOutput, error, "The deployment could not be read");
      // The run cannot be followed any more, so the operator may start
      // another one.
      executeButton.disabled = false;
      return;
    }
    showJob(job);
    if (!jobIsRunning(job)) {
      // The deployment is over, so the history knows it and the
      // operator may read the workload.
      executeButton.disabled = false;
      observeButton.disabled = false;
      await loadDeployments();
      return;
    }
  }
}

function resetObservation() {
  // The observation is a reading of its own. It waits for the operator,
  // and it never takes the place of the result of the deployment.
  findingsOutput.textContent =
    "The workload was not observed yet. Press Observe cluster to read it.";
  remediationOutput.textContent =
    "The agent proposes no action until the workload is observed.";
  markReady("work-view-findings", false);
  const tab = document.getElementById("work-tab-findings");
  if (tab) {
    tab.textContent = "Findings";
  }
  // The tab of the observation closes with the observation.
  selectTab("work", state.tabs.work);
}

function noteCard(text, label, decision) {
  // A note of the agent is a card as well, and it carries the colour of
  // the decision it is.
  const card = document.createElement("div");
  card.className = "card";
  const head = document.createElement("div");
  head.className = "card-head";
  const title = document.createElement("span");
  title.className = "card-title";
  title.textContent = text;
  head.appendChild(title);
  head.appendChild(badge(label || "finding", decision || "warn"));
  card.appendChild(head);
  return card;
}

function planCard(plan) {
  // The plan is a package as well: what it deploys, what the agent
  // found in the source, and the detail of it behind a toggle.
  const request = plan.request || {};
  const stack = plan.stack || {};
  const findings = plan.findings || [];
  const card = document.createElement("div");
  card.className = "card";
  const head = document.createElement("div");
  head.className = "card-head";
  const title = document.createElement("span");
  title.className = "card-title";
  title.textContent =
    "The plan of " + (request.service_name || "the application");
  head.appendChild(title);
  card.appendChild(head);

  const decisions = [{ text: request.target || "cloud", decision: "info" }];
  if (stack.language) {
    decisions.push({ text: stack.language, decision: "idle" });
  }
  if (stack.framework && stack.framework !== "unknown") {
    decisions.push({ text: stack.framework, decision: "idle" });
  }
  const values = stack.startup_values || [];
  if (values.length) {
    decisions.push({ text: values.length + " values", decision: "warn" });
  }
  const references = plan.key_vault_references || [];
  if (references.length) {
    decisions.push({
      text:
        references.length +
        (references.length === 1 ? " vault reference" : " vault references"),
      decision: "info",
    });
  }
  if (state.identity || plan.workload_identity) {
    decisions.push({ text: "the identity is ready", decision: "ok" });
  }
  decisions.push({
    text: findings.length ? findings.length + " findings" : "no finding",
    decision: findings.length ? "warn" : "ok",
  });
  card.appendChild(badgeRow(decisions));

  if ((stack.evidence || []).length) {
    const evidence = document.createElement("p");
    evidence.className = "card-reason";
    evidence.textContent = stack.evidence.join("\n");
    card.appendChild(evidence);
  }
  if (findings.length) {
    const list = document.createElement("div");
    list.className = "cards";
    findings.forEach((finding) => {
      list.appendChild(
        noteCard(
          typeof finding === "string" ? finding : finding.summary || "",
          "finding",
          "warn"
        )
      );
    });
    card.appendChild(list);
  }

  // The detail of the plan is a wall of text, and it sits behind a
  // toggle, so the reader sees the summary first.
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  summary.textContent = "The detail of the plan";
  const pre = document.createElement("pre");
  pre.className = "card-command";
  pre.textContent = describePlan(plan);
  details.appendChild(summary);
  details.appendChild(pre);
  card.appendChild(details);
  return card;
}

function renderPlan(container, plan) {
  if (!container) {
    return;
  }
  container.textContent = "";
  container.appendChild(planCard(plan));
}

function describePlan(plan) {
  return JSON.stringify(
    {
      id: plan.id,
      target: plan.request ? plan.request.target : "",
      stack: plan.stack,
      findings: plan.findings,
    },
    null,
    2
  );
}

function noteAboutRepositoryFixes(findings) {
  // A cause that lives in the repository is fixed by a commit, and a
  // restart of the pods would only repeat the failure. The panel says
  // so instead of showing an empty list of actions.
  const inRepository = (findings || []).filter(
    (finding) => finding.fix_scope === "repository"
  );
  if (!inRepository.length) {
    return "";
  }
  return (
    "no change on the cluster can fix this finding. The change is in the" +
    " repository:\n" +
    inRepository
      .map((finding) => "  " + finding.signature + ": " + finding.summary)
      .join("\n") +
    "\n\n"
  );
}

function labelFor(target) {
  if (target === "local") {
    return {
      button: "Deploy to the local cluster",
      note:
        "The local path builds the image, pushes it to the registry and" +
        " applies the manifests on this machine.",
    };
  }
  if (target === "vm") {
    return {
      button: "Deploy to the machine",
      note:
        "The machine path runs over SSH. The portal does not reach a" +
        " machine, so deploy it with 'deploy-agent vm-deploy --plan" +
        " <the plan file>'.",
    };
  }
  return {
    button: "Execute pipeline",
    note:
      "The cloud path creates the pipeline of the Azure DevOps" +
      " organization and runs it.",
  };
}

// -- the recommended next step -------------------------------------------

function kindLabel(kind) {
  // The panel says where the change lives, because a reader decides
  // what to do with it from that alone.
  if (kind === "secret") {
    return "the values the application reads";
  }
  if (kind === "repository") {
    return "the repository of the application";
  }
  return "the cluster";
}

function suggestionButtonLabel(item) {
  if (item.kind === "secret") {
    return "Supply the values";
  }
  if (item.kind === "repository") {
    return "Run the command";
  }
  return "Apply the step";
}

function describeSuggestion(item) {
  const lines = [];
  lines.push("[" + item.confidence + "] " + item.title);
  lines.push("  changes  : " + kindLabel(item.kind));
  if (item.reason) {
    lines.push("  reason   : " + item.reason);
  }
  if (item.keys && item.keys.length) {
    lines.push("  values   : " + item.keys.join(", "));
  }
  if (item.command) {
    lines.push("  command  : " + item.command);
  }
  return lines.join("\n");
}

function describeSuggestions(items) {
  if (!items || !items.length) {
    return "the agent sees no step that would fix the open findings";
  }
  return items.map(describeSuggestion).join("\n\n");
}

function parseValues(text) {
  // The file is read in the browser and never leaves it. The values
  // reach the cluster only when the operator presses the button.
  const values = {};
  String(text || "")
    .split("\n")
    .forEach((line) => {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith("#")) {
        return;
      }
      const sign = trimmed.indexOf("=");
      if (sign < 1) {
        return;
      }
      const key = trimmed.slice(0, sign).trim();
      let value = trimmed.slice(sign + 1).trim();
      if (value.startsWith('"') || value.startsWith("'")) {
        value = value.slice(1);
      }
      if (value.endsWith('"') || value.endsWith("'")) {
        value = value.slice(0, -1);
      }
      if (key) {
        values[key] = value;
      }
    });
  return values;
}

function renderSuggestions(items) {
  suggestionList.textContent = "";
  state.suggestions = items || [];
  if (!state.suggestions.length) {
    const empty = document.createElement("p");
    empty.className = "card-kind";
    empty.textContent =
      "the agent sees no step that would fix the open findings";
    suggestionList.appendChild(empty);
    return;
  }
  state.suggestions.forEach((item) => {
    const card = document.createElement("div");
    card.className = "card";

    const head = document.createElement("div");
    head.className = "card-head";
    const title = document.createElement("span");
    title.className = "card-title";
    title.textContent = item.title;
    const badge = document.createElement("span");
    badge.className = "badge " + confidenceDecision(item.confidence);
    badge.textContent = item.confidence;
    head.appendChild(title);
    head.appendChild(badge);
    card.appendChild(head);

    const reason = document.createElement("p");
    reason.className = "card-reason";
    reason.textContent = item.reason || "";
    card.appendChild(reason);

    const kind = document.createElement("p");
    kind.className = "card-kind";
    kind.textContent = "changes " + kindLabel(item.kind);
    card.appendChild(kind);

    if (item.keys && item.keys.length) {
      const keys = document.createElement("p");
      keys.className = "card-kind";
      keys.textContent = "values: " + item.keys.join(", ");
      card.appendChild(keys);
    }

    if (item.command) {
      const command = document.createElement("pre");
      command.className = "card-command";
      command.textContent = item.command;
      card.appendChild(command);
    }

    if (item.kind !== "repository" || item.command) {
      // A step of the repository that carries no command is a change in
      // the source of the application, and the agent never makes it.
      const button = document.createElement("button");
      button.type = "button";
      button.className = "card-action";
      button.textContent = suggestionButtonLabel(item);
      button.addEventListener("click", () => {
        runSuggestion(item);
      });
      card.appendChild(button);
    }

    suggestionList.appendChild(card);
  });
}

async function refreshSuggestions() {
  if (!state.planId) {
    return;
  }
  const url = state.jobId
    ? "/api/jobs/" + state.jobId + "/suggestion"
    : "/api/plans/" + state.planId + "/suggestion";
  suggestionButton.disabled = true;
  try {
    const result = await post(url, {});
    renderSuggestions(result.suggestions || []);
    // The recommendation is a view of the deployment, and it appears
    // when the agent has a step to offer.
    markReady("work-view-next", state.suggestions.length > 0);
    selectTab("work", state.tabs.work);
    suggestionNote.textContent = state.suggestions.length
      ? "the most confident step is first. A click runs it under the approval."
      : "the agent sees no step that would fix the open findings.";
  } catch (error) {
    suggestionNote.textContent =
      "the recommendation failed: " + error.message;
  } finally {
    suggestionButton.disabled = false;
  }
}

async function runSuggestion(item) {
  if (!item) {
    return;
  }
  if (item.kind === "secret") {
    // The values belong to the operator, so the panel asks for them.
    await loadSecret(item.keys);
    suggestionNote.textContent =
      "supply the values in the panel of the values, then the secret is created.";
    return;
  }
  if (item.kind === "repository") {
    if (!item.command) {
      // The agent never edits the source of an application.
      suggestionNote.textContent =
        "the change belongs to the repository: change the source of the" +
        " application, then deploy again.";
      return;
    }
    await runRepositoryStep(item);
    return;
  }
  if (!state.jobId) {
    suggestionNote.textContent =
      "the step acts on the cluster: deploy the plan first, then the step is" +
      " offered again.";
    return;
  }
  const approver = approverInput.value.trim();
  if (!approver) {
    suggestionNote.textContent =
      "the approver name is required: it names the person who approved the" +
      " change";
    return;
  }
  suggestionNote.textContent = "the step runs...";
  try {
    await post("/api/jobs/" + state.jobId + "/remediate", {
      action_id: item.id,
      approver: approver,
    });
    suggestionNote.textContent =
      "the step was applied to the deployment. The cluster carries the change.";
    await refreshSuggestions();
  } catch (error) {
    suggestionNote.textContent = "the step failed: " + error.message;
  }
}

async function runRepositoryStep(item) {
  // The command runs in a checkout of the source on this machine, and
  // never in a cluster: the cluster runs the image, and the image is
  // built from the source.
  const approver = changeApprover.value.trim();
  if (!approver) {
    suggestionNote.textContent =
      "the approver of the change is required: it names the person who" +
      " accepted the change, and it is not the approval of the deployment";
    return;
  }
  suggestionNote.textContent = "the command runs in the checkout of the source...";
  try {
    const result = await post("/api/plans/" + state.planId + "/repository-step", {
      step_id: item.id,
      approver: approver,
      repository_token: value(planForm, "token"),
    });
    state.changeApplied = true;
    changeOutput.textContent = result.diff || "The command changed nothing.";
    changeTarget.textContent =
      "the change lands in " + result.target + ": " + result.root;
    if (result.target === "local") {
      changeNote.textContent =
        "a person commits and pushes it. The next deployment builds the image" +
        " from this checkout, so the workload picks the change up.";
      publishButton.disabled = true;
    } else {
      changeNote.textContent =
        "publish the change to a branch of the repository, and the pipeline" +
        " builds that branch.";
      publishButton.disabled = false;
    }
    suggestionNote.textContent =
      "the command ran in the checkout of the source: " + result.command;
  } catch (error) {
    suggestionNote.textContent = "the command did not run: " + error.message;
  }
}

publishButton.addEventListener("click", async () => {
  if (!state.planId || !state.changeApplied) {
    return;
  }
  const approver = changeApprover.value.trim();
  if (!approver) {
    changeNote.textContent = "the approver of the change is required";
    return;
  }
  changeNote.textContent = "the change is pushed...";
  try {
    const result = await post(
      "/api/plans/" + state.planId + "/repository-step/publish",
      {
        approver: approver,
        repository_token: value(planForm, "token"),
      }
    );
    if (result.pushed) {
      // The branch holds the change, and the branch is the environment
      // of the change, so the environment can be deployed once the
      // change is there.
      state.branch = result.branch || "";
      if (environmentButton) {
        environmentButton.disabled = !state.branch;
      }
      if (environmentNote) {
        environmentNote.textContent =
          "the branch " + state.branch +
          " can be deployed as an environment of its own.";
      }
      changeNote.textContent =
        "the change was pushed to the branch " + result.branch + " of " +
        result.provider + ".";
    } else {
      changeNote.textContent =
        "the branch " + result.branch + " was not pushed: " + result.error;
    }
  } catch (error) {
    changeNote.textContent = "the change was not pushed: " + error.message;
  }
});

// -- the values the application reads ------------------------------------

function secretRow(key, readonly) {
  // A row holds the name of the value and the value itself. The names
  // the application reads are fixed, and a name the operator adds is a
  // value the detector could not see.
  const label = document.createElement("label");
  label.className = "field-row";
  const name = document.createElement("input");
  name.type = "text";
  name.className = "field-key";
  name.value = key || "";
  name.placeholder = "the name of the value";
  // The row carries the name of the value beside it, so a file that
  // names it finds the field it belongs to.
  name.setAttribute("data-key", key || "");
  if (readonly) {
    name.readOnly = true;
  }
  const value = document.createElement("input");
  value.type = "password";
  value.className = "field-value";
  value.autocomplete = "off";
  value.placeholder = "the value of " + (key || "the value");
  name.setAttribute(
    "title",
    "The name of the variable the application reads. A value the detector" +
      " could not see is named here."
  );
  value.setAttribute(
    "title",
    "The value itself. It reaches the cluster as a secret of the namespace" +
      " and it is never written into the plan, the job record or the log."
  );
  label.appendChild(name);
  label.appendChild(value);
  if (!readonly) {
    // A value the operator added can be taken away again.
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "field-remove";
    remove.textContent = "Remove";
    remove.setAttribute("title", "Remove this value from the plan.");
    remove.addEventListener("click", function () {
      removeRow(label);
    });
    label.appendChild(remove);
  }
  return label;
}

function showIdentity() {
  // The identity exists to read the vault, so the panel appears when the
  // plan names a value that lives in it, and not before.
  const references = state.references || [];
  if (!identityBox) {
    return;
  }
  identityBox.hidden = references.length === 0;
  if (!references.length) {
    identityNote.textContent = "";
    return;
  }
  identityButton.disabled = false;
  const identity = state.identity;
  if (identity) {
    identityNote.textContent =
      "the identity " +
      identity.identity_name +
      " reads the vault, and the service account " +
      identity.service_account +
      " runs as it. The manifests were rendered again: publish the" +
      " artifacts and deploy, so the pod runs as that service account.";
    identityButton.textContent = "Create the Azure identity again";
    return;
  }
  identityButton.textContent = "Create the Azure identity";
  const count = references.length;
  identityNote.textContent =
    (count === 1
      ? "the plan names 1 value that lives in the vault."
      : "the plan names " + count + " values that live in the vault.") +
    " The identity is what lets the cluster read" +
    (count === 1 ? " it" : " them") +
    ", and it is created once and can be created again.";
}

function renderSecretFields(result) {
  // The panel is redrawn when the agent reads the values again, and the
  // values the operator wrote stay in the fields: a recommendation must
  // not take away what the operator has already typed.
  const written = collectValues();
  secretFields.textContent = "";
  const required = result.required || [];
  const referenced = result.referenced || [];
  if (!required.length) {
    secretButton.disabled = true;
    secretNote.textContent = referenced.length
      ? "the application reads no value of its own: the values it reads live in Azure Key Vault and the cluster syncs them."
      : "the application reads no value, so it needs no secret.";
    return;
  }
  secretButton.disabled = false;
  required.forEach((key) => {
    const row = secretRow(key, true);
    const value = row.querySelector(".field-value");
    if (value && written[key]) {
      value.value = written[key];
    }
    secretFields.appendChild(row);
  });
  const absent = result.absent || [];
  const inVault = referenced.length
    ? " These values live in Azure Key Vault and the cluster syncs them: " +
      referenced.join(", ") +
      "."
    : "";
  if (result.reachable === false) {
    // The cluster could not be read, so the panel does not claim that a
    // value is missing. It names the values and stops there.
    secretNote.textContent =
      "the cluster could not be read, so the values the secret holds are not" +
      " known. The application reads: " +
      required.join(", ") +
      ".";
    return;
  }
  secretNote.textContent =
    (absent.length
      ? "the secret " +
        result.secret +
        " is missing " +
        absent.length +
        " of " +
        required.length +
        " values: " +
        absent.join(", ")
      : "the secret " +
        result.secret +
        " holds every value the application reads, in the namespace " +
        result.namespace +
        ".") + inVault;
}

async function loadSecret(keys) {
  if (!state.planId) {
    return;
  }
  try {
    const result = await get("/api/plans/" + state.planId + "/secret");
    state.secret = result;
    renderSecretFields(result);
    // The values are a view of the deployment, and they appear when the
    // application reads one.
    markReady(
      "work-view-values",
      ((result.required || []).length) > 0 || ((result.referenced || []).length) > 0
    );
    selectTab("work", state.tabs.work);
  } catch (error) {
    secretNote.textContent =
      "the values could not be read: " + error.message;
    return;
  }
  if (keys && keys.length) {
    // The step named the values, so the panel shows them and the first
    // of them takes the attention of the reader.
    const rows = secretRows();
    const named = rows.find((row) => {
      const name = row.querySelector(".field-key");
      return name && keys.indexOf((name.value || "").trim()) >= 0;
    });
    const first = named || rows[0];
    if (first) {
      const value = first.querySelector(".field-value");
      if (value) {
        value.focus();
      }
    }
  }
}

function secretRows() {
  return Array.prototype.slice.call(secretFields.querySelectorAll(".field-row"));
}

function collectValues() {
  const values = {};
  secretRows().forEach((row) => {
    const name = row.querySelector(".field-key");
    const value = row.querySelector(".field-value");
    const key = name ? (name.value || "").trim() : "";
    const text = value ? (value.value || "").trim() : "";
    if (key && text) {
      values[key] = text;
    }
  });
  return values;
}

function clearValues() {
  secretRows().forEach((row) => {
    const value = row.querySelector(".field-value");
    if (value) {
      value.value = "";
    }
  });
}

function applyValuesFromFile(values) {
  // The file fills the fields of the panel. A field the file names is
  // updated, a name the panel does not carry becomes a field of its
  // own, and the report names what the file did not bring.
  const filled = [];
  const empty = [];
  const known = {};
  secretRows().forEach((row) => {
    const name = row.querySelector(".field-key");
    const value = row.querySelector(".field-value");
    const key = name ? (name.value || "").trim() : "";
    if (!key) {
      // A field without a name is a field the operator has not named
      // yet, so a file cannot fill it.
      return;
    }
    known[key] = true;
    const text = values[key];
    if (text === undefined || text === "") {
      empty.push(key);
      return;
    }
    if (value) {
      value.value = text;
    }
    filled.push(key);
  });
  const added = [];
  Object.keys(values).forEach((key) => {
    if (known[key] || !values[key]) {
      return;
    }
    // The application reads a value the detector could not see, and the
    // file names it, so the panel gains a field for it.
    const row = secretRow(key, false);
    const value = row.querySelector(".field-value");
    if (value) {
      value.value = values[key];
    }
    secretFields.appendChild(row);
    added.push(key);
  });
  return { filled: filled, empty: empty, added: added };
}

async function loadSettings() {
  // The modes of the change are the ones the operator configured, so
  // the form offers only a target the agent can act on.
  try {
    const result = await get("/api/settings");
    const repository = result.repository || {};
    // The states of a deployment come from the agent, so the filter of
    // the history offers the states the agent writes and no other.
    const states = result.deployment_states || [];
    if (states.length && deploymentStatus) {
      const chosen = deploymentStatus.value || "";
      deploymentStatus.textContent = "";
      const every = document.createElement("option");
      every.value = "";
      every.textContent = "every state";
      deploymentStatus.appendChild(every);
      states.forEach(function (entry) {
        const option = document.createElement("option");
        option.value = entry.value;
        option.textContent = entry.label;
        deploymentStatus.appendChild(option);
        state.stateLabels[entry.value] = entry.label;
      });
      deploymentStatus.value = chosen;
    }
    const select = planForm.elements["changeTarget"];
    const options = Array.prototype.slice.call(select.options);
    const localEnabled = repository.local_enabled !== false;
    const remoteEnabled = repository.remote_enabled === true;
    options.forEach((option) => {
      const value = option.value;
      const needsLocal = value === "local" || value === "both";
      const needsRemote = value === "remote" || value === "both";
      option.disabled =
        (needsLocal && !localEnabled) || (needsRemote && !remoteEnabled);
    });
    if (!repository.remote_enabled) {
      changeModes.textContent =
        "a branch of the remote repository is not enabled on this machine, so" +
        " the change stays in the working copy.";
    } else {
      changeModes.textContent =
        "the change may stay in the working copy, go to a branch of the remote" +
        " repository, or both.";
    }
    const model = result.model || {};
    if (modelNote) {
      // The model is advisory, so the panel says which one is called and
      // whether it can be called at all.
      if (!model.provider || model.provider === "disabled") {
        modelNote.textContent =
          "the advisory model is switched off, so nothing is explained and no" +
          " step is ranked.";
      } else {
        modelNote.textContent =
          "the advisory model: " +
          model.provider +
          (model.model ? " with " + model.model : "") +
          (model.available ? "" : ", and it cannot be called yet");
      }
    }
  } catch (error) {
    // The portal works without the answer: the agent refuses a target
    // it cannot act on, and it says why.
  }
}

async function loadPrompts() {
  try {
    const result = await get("/api/prompts");
    const lines = [];
    Object.entries(result.prompts || {}).forEach(([name, prompt]) => {
      lines.push(name + " - " + prompt.purpose);
      lines.push("used by: " + prompt.used_by);
      if (prompt.documents) {
        // The guidance prompt carries the rule documents of the package,
        // which are long, so the panel names them and shows the head of
        // the prompt instead of the whole thing.
        lines.push("rules: " + prompt.documents);
        lines.push(prompt.system.slice(0, 400) + " ...");
      } else {
        lines.push(prompt.system);
      }
      lines.push("instruction: " + prompt.instruction);
      lines.push("");
    });
    promptsOutput.textContent = lines.join("\n");
  } catch (error) {
    promptsOutput.textContent = "the prompts could not be read: " + error.message;
  }
}

checkButton.addEventListener("click", async () => {
  const source = applySource();
  if (source === "folder") {
    // A folder on this machine is read directly, so there is no
    // provider to check and no credential to send.
    const folder = value(planForm, "folder");
    if (!folder) {
      checkOutput.textContent = "name the folder on this machine first";
      checkOutput.className = "note bad";
      return;
    }
    checkOutput.textContent = "the folder " + folder + " is read directly";
    checkOutput.className = "note ok";
    return;
  }
  const url = value(planForm, "repo");
  if (!url) {
    checkOutput.textContent = "enter the address of the repository first";
    checkOutput.className = "note bad";
    return;
  }
  const chosen = value(planForm, "provider");
  if (chosen === "local" || url.startsWith("/") || url.startsWith(".")) {
    // A folder on this machine is read directly, so there is no
    // provider to check and no credential to send.
    checkOutput.textContent = "the folder on this machine is read directly";
    checkOutput.className = "note ok";
    return;
  }
  checkOutput.textContent = "checking...";
  checkOutput.className = "note";
  try {
    const result = await post("/api/repositories/validate", {
      url: url,
      branch: value(planForm, "branch") || "",
      provider: value(planForm, "provider") || "auto",
      token: value(planForm, "token"),
    });
    if (result.accessible) {
      state.provider = result.provider;
      planForm.elements["provider"].value = result.provider;
      if (result.branch) {
        planForm.elements["branch"].value = result.branch;
      }
      checkOutput.textContent =
        result.provider + ": " + result.owner + "/" + result.repository +
        " on " + result.branch + ", readable";
      checkOutput.className = "note ok";
    } else {
      // The repository could not be read, and the operator has to fix
      // the address, the branch or the credential.
      checkOutput.className = "";
      checkOutput.textContent = "";
      checkOutput.appendChild(
        errorCard(
          {
            kind: "repository",
            title: "The repository could not be read",
            reason: result.reason || "the agent could not read the repository",
            hint:
              "Check the address of the repository, the branch it publishes" +
              " and the token of the repository. A private repository needs" +
              " a token with the read scope.",
            detail: "",
            decision: "warn",
          },
          "The repository could not be read"
        )
      );
    }
  } catch (error) {
    checkOutput.className = "";
    showFailure(checkOutput, error, "The check failed");
  }
});

// -- the values that live in Azure Key Vault --------------------------------

// The hints of the fields of a reference. They show on hover, so a
// reader learns what the field is without leaving the page.
const VAULT_HINTS = {
  name:
    "The name of the variable the application reads, for example" +
    " STRIPE_SECRET_KEY.",
  vault: "The address of the vault, https://<vault>.vault.azure.net.",
  secret: "The name of the secret inside the vault.",
  version: "The version of the secret. Empty means the current one.",
};

function removeRow(row) {
  // A row the operator added by mistake can be taken away again.
  const parent = row.parentNode;
  if (parent && parent.removeChild) {
    parent.removeChild(row);
  }
}

function keyVaultRow(reference) {
  // A reference names the value the application reads and the place of it
  // in the vault. The value itself is never typed here.
  const row = document.createElement("div");
  row.className = "vault-row";
  const fields = [
    { name: "name", label: "the name of the value", value: reference.name || "" },
    { name: "vault", label: "the address of the vault", value: reference.vault_uri || "" },
    { name: "secret", label: "the secret in the vault", value: reference.secret_name || "" },
    { name: "version", label: "the version", value: reference.version || "" },
  ];
  fields.forEach((field) => {
    const label = document.createElement("label");
    label.textContent = field.label;
    const input = document.createElement("input");
    input.type = "text";
    input.className = "vault-" + field.name;
    input.value = field.value;
    input.placeholder = field.label;
    input.setAttribute("title", VAULT_HINTS[field.name] || field.label);
    label.appendChild(input);
    row.appendChild(label);
  });
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "vault-remove";
  remove.textContent = "Remove";
  remove.setAttribute("title", "Remove this reference from the plan.");
  remove.addEventListener("click", function () {
    removeRow(row);
  });
  row.appendChild(remove);
  return row;
}

function keyVaultReferences() {
  // The references of the plan: the value the application reads and the
  // place of it in the vault. A row that names no value is a row the
  // operator has not filled in, so it is not sent.
  const references = [];
  if (!keyVaultFields) {
    return references;
  }
  Array.prototype.forEach.call(
    keyVaultFields.querySelectorAll(".vault-row"),
    (row) => {
      const name = row.querySelector(".vault-name").value.trim();
      const vault = row.querySelector(".vault-vault").value.trim();
      const secret = row.querySelector(".vault-secret").value.trim();
      const version = row.querySelector(".vault-version").value.trim();
      if (name && vault && secret) {
        references.push({
          name: name,
          vault_uri: vault,
          secret_name: secret,
          version: version,
        });
      }
    }
  );
  return references;
}

if (keyVaultAddButton) {
  keyVaultAddButton.addEventListener("click", () => {
    keyVaultFields.appendChild(keyVaultRow({}));
    keyVaultNote.textContent =
      "the reference names the value the application reads, the vault and" +
      " the secret in it; the value itself stays in the vault";
  });
}

planForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const port = value(planForm, "port");
  const path = applyPath();
  const source = applySource();
  // The source decides where the code comes from. A folder on this
  // machine is read directly, and a deployment of the agent is repeated
  // with the inputs it holds.
  let repositoryUrl = value(planForm, "repo");
  let provider = state.provider || value(planForm, "provider") || "auto";
  if (source === "folder") {
    repositoryUrl = value(planForm, "folder");
    provider = "local";
  }
  if (!repositoryUrl) {
    planOutput.textContent = "The source of the deployment is empty.";
    return;
  }
  const body = {
    repository: {
      provider: provider,
      url: repositoryUrl,
      branch: value(planForm, "branch") || "",
    },
    repository_token: value(planForm, "token"),
    service_name: value(planForm, "service"),
    target: path,
    namespace: value(planForm, "namespace") || "",
    container_port: port ? Number(port) : null,
    image_repository: value(planForm, "imageRepository"),
    image_registry: value(planForm, "registry"),
    live_url_host: value(planForm, "host"),
    repository_change_target: value(planForm, "changeTarget") || "",
    extra_prompts: instructionTexts(),
    key_vault_references: keyVaultReferences(),
  };
  // The path decides what the plan carries. A machine holds no pipeline
  // and no kubeconfig, so the plan of that path holds neither.
  if (path !== "vm") {
    body.kubeconfig = value(planForm, "kubeconfig");
    body.context = value(planForm, "context");
    body.workspace_repository = value(planForm, "workspaceRepo")
      ? { provider: "local", url: value(planForm, "workspaceRepo"), branch: "main" }
      : null;
    body.workspace_path = value(planForm, "workspacePath");
  }
  if (path === "cloud") {
    body.service_connections = {
      source: value(planForm, "sourceEndpoint"),
      registry: value(planForm, "registryEndpoint"),
      cluster: value(planForm, "clusterEndpoint"),
    };
  }

  planOutput.textContent = "Generating plan...";
  try {
    const plan = await post("/api/plans", body);
    state.planId = plan.id;
    state.target = plan.request ? plan.request.target : "cloud";
    const label = labelFor(state.target);
    executeButton.disabled = false;
    executeButton.textContent = label.button;
    deployNote.textContent = label.note;
    renderPlan(planOutput, plan);
    state.identity = plan.workload_identity || null;
    state.references = plan.key_vault_references || [];
    showIdentity();
    // A plan that was built leaves no failure behind.
    planError.textContent = "";
    // The deployment of the page appears with its plan, and the tabs
    // that have content are the ones the reader may open.
    state.planRequest = plan.request || {};
    state.planFindings = (plan.findings || []).length;
    markReady("work-view-plan", true);
    markReady("work-view-next", false);
    markReady("work-view-values", false);
    markReady("work-view-changes", true);
    resetObservation();
    showWorkbench();
    selectTab("work", "work-tab-plan");
    suggestionButton.disabled = false;
    state.changeTarget = value(planForm, "changeTarget") || "local";
    state.changeApplied = false;
    changeOutput.textContent = "No change yet.";
    changeNote.textContent = "";
    publishButton.disabled = true;
    changeTarget.textContent =
      "the changes of this deployment land in " + state.changeTarget + ".";
    promptText.value = "";
    promptButton.disabled = false;
    showInstructions(plan.request ? plan.request.extra_prompts : []);
    await loadSecret();
    await refreshSuggestions();
  } catch (error) {
    // The plan could not be built. The failure belongs to the panel that
    // asked for the plan, because the deployment it would have opened
    // does not exist yet.
    showFailure(planError, error, "The plan could not be built");
  }
});

executeButton.addEventListener("click", async () => {
  if (!state.planId) {
    return;
  }
  const approver = approverInput.value.trim();
  if (!approver) {
    jobOutput.textContent =
      "the approver name is required: it names the person who approved the change";
    return;
  }
  executeButton.disabled = true;
  jobOutput.textContent = "The deployment is running...";
  try {
    const job = await post("/api/jobs", { approver: approver });
    state.jobId = job.id;
    showJob(job);
    // The observation is a reading of its own, and it waits for the
    // operator. It waits for the deployment too: a workload that is
    // still being deployed is not one to read.
    observeButton.disabled = jobIsRunning(job);
    resetObservation();
    await refreshSuggestions();
    if (jobIsRunning(job)) {
      // The deployment goes on in the background, so the panel watches
      // it until it is over.
      watchJob(job.id);
    }
  } catch (error) {
    // The agent answers a failure with the reason of it, and the reason
    // is what the operator has to fix, so it is shown as it came.
    showFailure(jobOutput, error, "The deployment failed");
    executeButton.disabled = false;
    // The attempt is in the history, so the reader sees it there too.
    await loadDeployments();
  }
});

observeButton.addEventListener("click", async () => {
  if (!state.jobId) {
    return;
  }
  try {
    const job = await post("/api/jobs/" + state.jobId + "/observe", {});
    renderFindings(
      findingsOutput,
      job.findings || [],
      job.extra ? job.extra.observation_note : ""
    );
    const remediation = await get("/api/jobs/" + state.jobId + "/remediation");
    renderActions(
      remediationOutput,
      remediation.actions,
      noteAboutRepositoryFixes(job.findings || [])
    );
    // The observation is a view of its own, and it appears when the
    // operator has asked for it.
    markReady("work-view-findings", true);
    const count = (job.findings || []).length;
    const tab = document.getElementById("work-tab-findings");
    if (tab) {
      tab.textContent = count ? "Findings (" + count + ")" : "Findings";
    }
    selectTab("work", "work-tab-findings");
    await refreshSuggestions();
  } catch (error) {
    // The observation failed, and the panel behind the tab carries the
    // reason of it, so the tab opens and the reader sees it.
    showFailure(findingsOutput, error, "The workload could not be observed");
    markReady("work-view-findings", true);
    selectTab("work", "work-tab-findings");
  }
});

suggestionButton.addEventListener("click", async () => {
  await refreshSuggestions();
});

addValueButton.addEventListener("click", () => {
  // A value the detector cannot see is still a value the application
  // reads, so the operator names it.
  const row = secretRow("", false);
  secretFields.appendChild(row);
  const name = row.querySelector(".field-key");
  if (name) {
    name.focus();
  }
});

secretForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!state.planId) {
    secretNote.textContent = "generate a plan first";
    return;
  }
  const approver = secretApprover.value.trim();
  if (!approver) {
    secretNote.textContent =
      "the approver name is required: it names the person who approved the change";
    return;
  }
  const values = collectValues();
  if (!Object.keys(values).length) {
    secretNote.textContent = "no value was supplied, so there is nothing to create";
    return;
  }
  secretButton.disabled = true;
  try {
    const result = await post("/api/plans/" + state.planId + "/secret", {
      values: values,
      approver: approver,
    });
    clearValues();
    const absent = result.absent || [];
    const restart = result.restarted
      ? " The workload was restarted, so its pods read the values now."
      : " The workload was not running yet, so it reads the values when it" +
        " starts.";
    const declared = result.declared || [];
    const declaration = declared.length
      ? " The plan now reads " +
        declared.join(", ") +
        ", and the workload reads them: deploy again so it picks them up."
      : "";
    await loadSecret();
    secretNote.textContent = (absent.length
      ? "the secret " +
        result.secret +
        " now holds " +
        result.keys.length +
        " values in the namespace " +
        result.namespace +
        ". Still absent: " +
        absent.join(", ") +
        "."
      : "the secret " +
        result.secret +
        " holds every value the application reads, in the namespace " +
        result.namespace +
        ".") + restart + declaration;
  } catch (error) {
    secretNote.textContent = "the secret was not created: " + error.message;
  } finally {
    secretButton.disabled = false;
  }
});

identityButton.addEventListener("click", async () => {
  if (!state.planId) {
    identityNote.textContent = "generate a plan first";
    return;
  }
  const approver = identityApprover.value.trim();
  if (!approver) {
    identityNote.textContent =
      "the approver name is required: it names the person who approved the change";
    return;
  }
  identityButton.disabled = true;
  identityNote.textContent = "The identity is being created...";
  try {
    const result = await post("/api/plans/" + state.planId + "/azure-identity", {
      approver: approver,
    });
    state.identity = {
      identity_name: result.identity_name,
      client_id: result.client_id,
      service_account: result.service_account,
      namespace: result.namespace,
      subject: result.subject,
      issuer: result.issuer,
      vaults: result.vaults || [],
    };
    identityButton.disabled = false;
    showIdentity();
  } catch (error) {
    // The failure is shown where the identity would have been, so the
    // reader finds it without looking for it.
    identityButton.disabled = false;
    showFailure(identityNote, error, "The Azure identity was not created");
  }
});

secretTemplateButton.addEventListener("click", async () => {
  if (!state.planId) {
    secretNote.textContent =
      "generate the plan first: the template names the values the" +
      " application reads.";
    return;
  }
  try {
    const result = await get("/api/plans/" + state.planId + "/secret/template");
    // The template holds no value, so it travels in the page as text
    // and the browser writes it to the disk of the operator.
    secretTemplateLink.href =
      "data:text/plain;charset=utf-8," + encodeURIComponent(result.content);
    secretTemplateLink.download = result.filename || "values.env";
    secretTemplateLink.hidden = false;
    if (typeof secretTemplateLink.click === "function") {
      secretTemplateLink.click();
    }
    secretNote.textContent =
      "the template holds the names of " +
      (result.keys || []).length +
      " values and no value at all. Fill it in, then read it back here.";
  } catch (error) {
    secretNote.textContent = "the template could not be read: " + error.message;
  }
});

secretFile.addEventListener("change", async () => {
  const file = secretFile.files && secretFile.files[0];
  if (!file) {
    return;
  }
  const text = await file.text();
  const values = parseValues(text);
  const report = applyValuesFromFile(values);
  const parts = [];
  if (report.filled.length) {
    parts.push(
      "the file filled " +
        report.filled.length +
        " of the fields: " +
        report.filled.join(", ") +
        "."
    );
  }
  if (report.added.length) {
    parts.push(
      "it added " +
        report.added.length +
        " field(s) the panel did not name: " +
        report.added.join(", ") +
        "."
    );
  }
  if (report.empty.length) {
    parts.push(
      "the file did not carry " +
        report.empty.length +
        " of them: " +
        report.empty.join(", ") +
        "."
    );
  }
  if (!parts.length) {
    parts.push("the file carried no value, so no field was filled.");
  }
  secretNote.textContent =
    parts.join(" ") +
    " The file was read in the browser, and the values are sent when the" +
    " secret is created.";
});

promptButton.addEventListener("click", async () => {
  if (!state.planId) {
    promptNote.textContent =
      "generate the plan first: the instruction belongs to a deployment.";
    return;
  }
  const text = (promptText.value || "").trim();
  if (!text) {
    promptNote.textContent = "the instruction is empty.";
    return;
  }
  promptNote.textContent = "the instruction is added...";
  try {
    const result = await post("/api/plans/" + state.planId + "/prompt", {
      text: text,
    });
    promptText.value = "";
    promptNote.textContent =
      "the deployment carries " + result.extra_prompts.length + " instruction(s).";
    showInstructions(result.extra_prompts);
  } catch (error) {
    promptNote.textContent = "the instruction was not added: " + error.message;
  }
});

themeButton.addEventListener("click", () => {
  setTheme(currentTheme() === "light" ? "dark" : "light");
});

// The path is the first choice of the deployment, so the fields of the
// other paths are hidden as soon as it is made.
planForm.addEventListener("change", (event) => {
  if (event.target && event.target.name === "target") {
    applyPath();
  }
});

function sourceOf(button) {
  // The name of the source is taken from the identifier of the button,
  // so the page and the script agree on it.
  const id = (button && button.id) || "";
  if (id.indexOf("folder") >= 0) {
    return "folder";
  }
  if (id.indexOf("previous") >= 0) {
    return "previous";
  }
  return "repository";
}

[sourceRepository, sourceFolder, sourcePrevious].forEach((button) => {
  if (!button) {
    return;
  }
  button.addEventListener("click", () => {
    state.source = sourceOf(button);
    applySource();
    fillPreviousDeployments(state.deployments);
  });
});

if (previousButton) {
  previousButton.addEventListener("click", () => {
    const id = previousDeployment ? (previousDeployment.value || "") : "";
    const record = state.deployments.find((item) => item.id === id);
    if (!record) {
      if (previousNote) {
        previousNote.textContent = "the deployment is not known";
      }
      return;
    }
    prefillFromDeployment(record);
  });
}

if (deploymentsRefresh) {
  deploymentsRefresh.addEventListener("click", async () => {
    await loadDeployments();
    await loadIssues();
  });
}

[deploymentService, deploymentTarget, deploymentStatus].forEach((select) => {
  if (!select) {
    return;
  }
  select.addEventListener("change", async () => {
    await loadDeployments();
  });
});

if (environmentButton) {
  environmentButton.addEventListener("click", async () => {
    await deployEnvironment();
  });
}

// The prompts are read after every element is bound, so the token field
// is defined when the request carries the header.
bindTabs("history");
bindTabs("work");
selectTab("history", "history-tab-deployments");
loadPrompts();
loadSettings();
loadDeployments();
loadIssues();
applyPath();
applySource();
syncTheme();

// The portal is a plain script in the browser, so what it writes for a
// reader is exported for the test that reads the same text.
if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    describeJob: describeJob,
    describePlan: describePlan,
    describeSuggestion: describeSuggestion,
    describeSuggestions: describeSuggestions,
    suggestionButtonLabel: suggestionButtonLabel,
    kindLabel: kindLabel,
    parseValues: parseValues,
    renderSuggestions: renderSuggestions,
    refreshSuggestions: refreshSuggestions,
    loadSecret: loadSecret,
    runSuggestion: runSuggestion,
    collectValues: collectValues,
    loadSettings: loadSettings,
    applyPath: applyPath,
    currentTheme: currentTheme,
    setTheme: setTheme,
    syncTheme: syncTheme,
    showInstructions: showInstructions,
    instructionTexts: instructionTexts,
    applySource: applySource,
    sourceOf: sourceOf,
    setValue: setValue,
    statusLabel: statusLabel,
    describeDeployment: describeDeployment,
    deploymentCard: deploymentCard,
    renderDeployments: renderDeployments,
    loadDeployments: loadDeployments,
    fillPreviousDeployments: fillPreviousDeployments,
    prefillFromDeployment: prefillFromDeployment,
    renderIssues: renderIssues,
    loadIssues: loadIssues,
    renderProgress: renderProgress,
    showJob: showJob,
    watchJob: watchJob,
    jobIsRunning: jobIsRunning,
    elapsedText: elapsedText,
    deployEnvironment: deployEnvironment,
    selectTab: selectTab,
    markReady: markReady,
    bindTabs: bindTabs,
    showWorkbench: showWorkbench,
    state: state,
  };
}
