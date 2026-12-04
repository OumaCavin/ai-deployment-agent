const state = { planId: null, jobId: null, provider: "auto" };

async function loadPrompts() {
  try {
    const result = await get("/api/prompts");
    const lines = [];
    Object.entries(result.prompts || {}).forEach(([name, prompt]) => {
      lines.push(name + " - " + prompt.purpose);
      lines.push("used by: " + prompt.used_by);
      lines.push(prompt.system);
      lines.push("instruction: " + prompt.instruction);
      lines.push("");
    });
    promptsOutput.textContent = lines.join("\n");
  } catch (error) {
    promptsOutput.textContent = "the prompts could not be read: " + error.message;
  }
}

loadPrompts();

const planForm = document.getElementById("plan-form");
const planOutput = document.getElementById("plan-output");
const findingsOutput = document.getElementById("findings-output");
const remediationOutput = document.getElementById("remediation-output");
const approverInput = document.getElementById("approver");
const executeButton = document.getElementById("execute-button");
const observeButton = document.getElementById("observe-button");
const tokenInput = document.getElementById("portal-token");
const checkButton = document.getElementById("check-button");
const checkOutput = document.getElementById("check-output");
const promptsOutput = document.getElementById("prompts-output");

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

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: headers({ "Content-Type": "application/json" }),
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(detail);
  }
  return response.json();
}

async function get(url) {
  const response = await fetch(url, { headers: headers() });
  if (!response.ok) {
    throw new Error(await response.text());
  }
  return response.json();
}

function value(form, name) {
  const element = form.elements[name];
  return element ? element.value : "";
}

checkButton.addEventListener("click", async () => {
  const url = value(planForm, "repo");
  if (!url) {
    checkOutput.textContent = "enter the address of the repository first";
    checkOutput.className = "note bad";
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
      checkOutput.textContent = "not readable: " + result.reason;
      checkOutput.className = "note bad";
    }
  } catch (error) {
    checkOutput.textContent = "the check failed: " + error.message;
    checkOutput.className = "note bad";
  }
});

planForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const port = value(planForm, "port");
  const body = {
    repository: {
      provider: state.provider || value(planForm, "provider") || "auto",
      url: value(planForm, "repo"),
      branch: value(planForm, "branch") || "",
    },
    repository_token: value(planForm, "token"),
    service_name: value(planForm, "service"),
    target: value(planForm, "target") || "cloud",
    namespace: value(planForm, "namespace") || "default",
    container_port: port ? Number(port) : null,
    image_repository: value(planForm, "imageRepository"),
    image_registry: value(planForm, "registry"),
    live_url_host: value(planForm, "host"),
    workspace_repository: value(planForm, "workspaceRepo")
      ? { provider: "local", url: value(planForm, "workspaceRepo"), branch: "main" }
      : null,
    workspace_path: value(planForm, "workspacePath"),
    kubeconfig: value(planForm, "kubeconfig"),
    context: value(planForm, "context"),
    service_connections: {
      source: value(planForm, "sourceEndpoint"),
      registry: value(planForm, "registryEndpoint"),
      cluster: value(planForm, "clusterEndpoint"),
    },
  };

  planOutput.textContent = "Generating plan...";
  try {
    const plan = await post("/api/plans", body);
    state.planId = plan.id;
    executeButton.disabled = false;
    planOutput.textContent = JSON.stringify(
      { id: plan.id, stack: plan.stack, findings: plan.findings },
      null,
      2
    );
  } catch (error) {
    planOutput.textContent = "Plan failed: " + error.message;
  }
});

executeButton.addEventListener("click", async () => {
  if (!state.planId) {
    return;
  }
  executeButton.disabled = true;
  try {
    const job = await post("/api/jobs", { approver: approverInput.value || "unknown" });
    state.jobId = job.id;
    observeButton.disabled = false;
    findingsOutput.textContent = JSON.stringify(job, null, 2);
  } catch (error) {
    findingsOutput.textContent = "Execution failed: " + error.message;
    executeButton.disabled = false;
  }
});

observeButton.addEventListener("click", async () => {
  if (!state.jobId) {
    return;
  }
  try {
    const job = await post("/api/jobs/" + state.jobId + "/observe", {});
    findingsOutput.textContent = JSON.stringify(job.findings, null, 2);
    const remediation = await get("/api/jobs/" + state.jobId + "/remediation");
    remediationOutput.textContent = JSON.stringify(remediation.actions, null, 2);
  } catch (error) {
    findingsOutput.textContent = "Observation failed: " + error.message;
  }
});
