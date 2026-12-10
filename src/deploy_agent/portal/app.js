const state = { planId: null, jobId: null, provider: "auto", target: "" };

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
const deployNote = document.getElementById("deploy-note");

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
    (extra.steps || []).forEach((entry, index) => {
      const outcome = entry.returncode === 0 ? "ok" : "failed";
      lines.push("  " + (index + 1) + ". " + entry.purpose + ": " + outcome);
      lines.push("     " + entry.command);
    });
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
  lines.push(JSON.stringify(job, null, 2));
  return lines.join("\n");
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
    namespace: value(planForm, "namespace") || "",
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
    state.target = plan.request ? plan.request.target : "cloud";
    const label = labelFor(state.target);
    executeButton.disabled = false;
    executeButton.textContent = label.button;
    deployNote.textContent = label.note;
    planOutput.textContent = describePlan(plan);
  } catch (error) {
    planOutput.textContent = "Plan failed: " + error.message;
  }
});

executeButton.addEventListener("click", async () => {
  if (!state.planId) {
    return;
  }
  const approver = approverInput.value.trim();
  if (!approver) {
    findingsOutput.textContent =
      "the approver name is required: it names the person who approved the change";
    return;
  }
  executeButton.disabled = true;
  try {
    const job = await post("/api/jobs", { approver: approver });
    state.jobId = job.id;
    observeButton.disabled = false;
    findingsOutput.textContent = describeJob(job);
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
    remediationOutput.textContent =
      noteAboutRepositoryFixes(job.findings || []) +
      JSON.stringify(remediation.actions, null, 2);
  } catch (error) {
    findingsOutput.textContent = "Observation failed: " + error.message;
  }
});

// The prompts are read after every element is bound, so the token field
// is defined when the request carries the header.
loadPrompts();

// The portal is a plain script in the browser, so what it writes for a
// reader is exported for the test that reads the same text.
if (typeof module !== "undefined" && module.exports) {
  module.exports = { describeJob: describeJob, describePlan: describePlan };
}

