# AI Deployment Agent

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![Uvicorn](https://img.shields.io/badge/Uvicorn-0.27%2B-499848.svg)](https://www.uvicorn.org/)
[![HTTPX](https://img.shields.io/badge/HTTPX-0.26%2B-2D5F8E.svg)](https://www.python-httpx.org/)
[![Pydantic](https://img.shields.io/badge/Pydantic-v2-8641B4.svg)](https://docs.pydantic.dev/)
[![PyYAML](https://img.shields.io/badge/PyYAML-6.0%2B-6B8B43.svg)](https://pyyaml.org/)
[![Kubernetes](https://img.shields.io/badge/Kubernetes-manifests-326CE5.svg)](https://kubernetes.io/)
[![Docker](https://img.shields.io/badge/Docker-image-2496ED.svg)](https://www.docker.com/)
[![AzureDevOps](https://img.shields.io/badge/Azure%20DevOps-pipeline-0078D4.svg)](https://azure.microsoft.com/products/devops)
[![AzureKeyVault](https://img.shields.io/badge/Azure%20Key%20Vault-workload%20identity-0078D4.svg)](https://azure.microsoft.com/products/key-vault)
[![Repositories](https://img.shields.io/badge/repositories-Bitbucket%20Cloud%20and%20GitHub-0052CC.svg)](https://bitbucket.org/oumacavin/ai-deployment-agent/)
[![CI](https://github.com/OumaCavin/ai-deployment-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/OumaCavin/ai-deployment-agent/actions/workflows/ci.yml)
[![Delivery](https://img.shields.io/badge/delivery-container%20registry%20to%20cluster-0078D4.svg)](azure-pipelines.yml)
[![Tests](https://img.shields.io/badge/tests-672%20passed-3FB950.svg)](tests/)
[![Diagrams](https://img.shields.io/badge/diagrams-34%20Mermaid%20views-8A2BE2.svg)](docs/ARCHITECTURE.md)
[![License](https://img.shields.io/badge/license-MIT-3FB950.svg)](LICENSE)

Zero-touch deployments from a source repository to a Kubernetes cluster, with a
human approval in front of every state change.

Phase 1 links Bitbucket Cloud to Azure DevOps to Kubernetes: the agent reads a
repository, detects the stack, writes a Dockerfile, a pipeline definition and
Kubernetes manifests, publishes them to a workspace repository, creates the
Azure DevOps pipeline and reports the live URL. Phase 2 adds the observability
loop: the agent reads cluster logs, classifies the failure, proposes a fix and
applies it only after an approval.

Author: Cavin Otieno (OumaCavin)

## Design stance

What the agent writes is Infrastructure as Code. The container file, the
pipeline and the manifests are generated, reviewed and committed like any
other code, and every one of them is checked against the practices of the
platform before it is published.

The agent is a deterministic artifact compiler with a narrow advisory model
step, not an autonomous decision maker.

- Container, pipeline and manifest files come from reviewed templates, so a
  build agent always receives reproducible input.
- The language model is used for explanation and for proposing a change. It
  never selects a remediation and never edits application source.
- Repository content is treated as untrusted data. It is never concatenated
  into a system prompt and never allowed to change the target cluster, the
  namespace or the credentials.
- Every state change requires an approver, and every action is written to an
  append-only audit log.

## Layout

```mermaid
flowchart TD
    SRC["src/deploy_agent"]
    SRC --> CONFIG["config.py - settings loaded from the environment"]
    SRC --> ENVFILE["envfile.py - loader for the local environment file"]
    SRC --> ERRORS["errors.py - configuration errors with an operator-facing remedy"]
    SRC --> MODELS["models.py - domain models for requests, plans, jobs and findings"]
    SRC --> REPOS["repositories.py - address parsing and provider resolution"]
    SRC --> DETECT["detection.py - stack detection with recorded evidence"]
    SRC --> GENERATORS["generators - Dockerfile, pipeline and manifest generation"]
    SRC --> INTEGRATIONS["integrations - Azure DevOps, Bitbucket, Kubernetes and model adapters"]
    SRC --> DIAGNOSIS["diagnosis.py - failure classification and remediation proposals"]
    SRC --> ORCH["orchestrator.py - state machine, approval gates and audit trail"]
    SRC --> API["api.py - the HTTP portal"]
    SRC --> CLI["cli.py - the command line interface"]
    SRC --> PORTAL["portal - the browser interface"]
```

The raw source of the diagram is in
[docs/diagrams/source-layout.mmd](docs/diagrams/source-layout.mmd).

## Diagrams

Every diagram in this project is stored as raw Mermaid under
`docs/diagrams`, so GitHub renders each file directly. The sources are also
embedded in the documentation as fenced blocks.

```mermaid
flowchart LR
    dev["Developer"]
    portal["Deployment portal and CLI"]
    agent["AI Deployment Agent"]
    bb[("Bitbucket Cloud")]
    ado["Azure DevOps Pipelines"]
    acr[("Container registry")]
    k8s[("Kubernetes cluster")]
    kind[("kind cluster on the machine of the operator")]
    vm[("Virtual machine over SSH")]
    url["Public URL"]

    dev -->|"repository, branch, target, approver"| portal
    portal --> agent
    agent -->|"reads source"| bb
    agent -->|"creates pipeline, queues run, polls build"| ado
    ado -->|"builds and pushes image"| acr
    ado -->|"applies manifests"| k8s
    k8s --> url
    agent -->|"builds, pushes and applies on the machine of the operator"| kind
    agent -->|"builds, pushes, copies the compose file and starts it"| vm
    vm --> url
    agent -->|"observes pods, events and logs"| k8s
    agent -->|"live URL, findings and proposed fix"| dev
```

Key diagrams:

- [System context](docs/diagrams/system-context.mmd)
- [The deployment paths](docs/diagrams/deployment-paths.mmd)
- [The local path](docs/diagrams/local-path.mmd)
- [The machine path](docs/diagrams/machine-path.mmd)
- [Conformance checks](docs/diagrams/conformance-checks.mmd)
- [The origin of a failure](docs/diagrams/failure-origin.mmd)
- [Configuration precedence](docs/diagrams/configuration-precedence.mmd)
- [Workspace topology](docs/diagrams/workspace-topology.mmd)
- [Bitbucket integration](docs/diagrams/bitbucket-integration.mmd)
- [Repository resolution](docs/diagrams/repository-resolution.mmd)
- [Service connection matrix](docs/diagrams/service-connection-matrix.mmd)
- [Credential flow](docs/diagrams/credential-flow.mmd)
- [The two tokens of the portal](docs/diagrams/portal-credentials.mmd)
- [Container architecture](docs/diagrams/container-architecture.mmd)
- [Deployment sequence](docs/diagrams/deployment-sequence.mmd)
- [Job state machine](docs/diagrams/job-state-machine.mmd)
- [Security trust boundaries](docs/diagrams/security-trust-boundaries.mmd)
- [Failure taxonomy](docs/diagrams/failure-taxonomy.mmd)
- [Continuous delivery](docs/diagrams/ci-cd-pipeline.mmd)
- [The delivery topology](docs/diagrams/delivery-topology.mmd)
- [The source layout](docs/diagrams/source-layout.mmd)
- [The workspace artifacts](docs/diagrams/workspace-artifacts.mmd)

The full index is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Getting started

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Put the Atlassian API token in `.env`, then check what the agent actually
found. The file is read automatically and a value exported in the shell always
wins over the file:

```bash
deploy-agent doctor
```

The report never prints a secret. It states which integrations are configured
and, when a credential is missing, the exact variables to add.

There are two ways to deploy, and they do not read the configuration of each
other. Take the one that matches the cluster you have.

| | the local path | the cloud path |
| --- | --- | --- |
| needs | Docker, kind and kubectl | an Azure DevOps organization and a token |
| needs a cloud account | no | yes |
| plan | `deploy-agent plan --target local ...` | `deploy-agent plan --target cloud ...` |
| deploy | `deploy-agent local-deploy --plan plan.json` | `deploy-agent execute --plan plan.json --approver <name>` |
| guide | [Validate the whole agent locally](#validate-the-whole-agent-locally) | [Azure DevOps setup](#azure-devops-setup) |

### The local path first

The local path needs no cloud account and no Azure subscription, so it is the
one to take first. Every step of it is in
[Validate the whole agent locally](#validate-the-whole-agent-locally), and the
shortest version of it is:

```bash
# 1. the cluster and the registry on this machine
./scripts/setup_local_registry.sh

# 2. the plan: the target decides which path the plan belongs to
deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world \
  --target local \
  --service hello-world --namespace apps --image-repository helloworld \
  --registry localhost:5000 --registry-endpoint local-registry \
  --output plan.json

# 3. build the image, push it and apply the manifests
deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent --output job.json

# 4. the endpoint
kubectl --context kind-kind-deploy-agent port-forward service/hello-world -n apps 8080:80

# 5. the diagnosis of the workload
deploy-agent observe --job job.json --plan plan.json --output job.json

# 6. the verification: the workload answers and the repository reproduces the plan
deploy-agent verify --plan plan.json --destination ../deployment-workspace \
  --url http://localhost:8080/
```

### The cloud path

The cloud path needs an Azure DevOps organization, a personal access token and
the three service connections. Create them once with the commands in
[Azure DevOps setup](#azure-devops-setup).

```bash
# 1. the plan
deploy-agent plan \
  --repo https://bitbucket.org/oumacavin/hello-world \
  --target cloud \
  --service hello-world \
  --namespace apps \
  --image-repository helloworld \
  --host app.example.com \
  --workspace-repo oumacavin/deployment-workspace \
  --workspace-repo-type bitbucket \
  --source-endpoint bitbucket-cloud \
  --registry-endpoint acr-service-connection \
  --cluster-endpoint kubernetes-service-connection \
  --output plan.json

# 2. the workspace repository, which holds the artifacts of every application
deploy-agent repo-clone \
  --repo https://bitbucket.org/oumacavin/deployment-workspace \
  --destination ../deployment-workspace

# 3. the artifacts into the workspace repository
deploy-agent publish --plan plan.json --destination ../deployment-workspace

# 4. commit and push them: Azure DevOps reads the definition from the repository
git -C ../deployment-workspace add .
git -C ../deployment-workspace commit -m "feat(pipeline): add the generated deployment pipeline"
git -C ../deployment-workspace push

# 5. create the pipeline, queue the run and poll it, under an approval
deploy-agent execute --plan plan.json --approver cavin.otieno --output job.json

# 6. the diagnosis of the workload
deploy-agent observe --job job.json --plan plan.json --output job.json
```

The clone of step 2 carries the credential through an askpass helper, so the
token reaches neither the address of the clone nor the history of the shell.
The push of step 4 reads it from the environment, so load the environment
file before it:

```bash
set -a; . ./.env; set +a
```

Start the portal:

```bash
deploy-agent serve --host 127.0.0.1 --port 8000
```

## Any repository address

The platform serves several internal teams, so the repository is never a fixed
one. A developer pastes the address of the repository they want to deploy and
the agent works out the rest:

- The provider is read from the address. A Bitbucket address is read by the
  Bitbucket connector and a GitHub address by the GitHub connector. An
  address of any other host is refused before a credential is sent anywhere.
- The branch is read from the repository as well. Leave the branch field
  empty and the agent uses the branch the repository publishes by default.
- The stack is detected from the files it finds: .NET, Node.js, Python, Java
  and Go, with the runtime version and the start command taken from the
  project files. The start command only names a file the repository
  carries, so the image never starts an entry point that is not there.
  A repository without a runtime is reported as such, with a finding that
  asks for the runtime, instead of being given a guessed one.
- The base image carries the version the project asks for: the node range
  of the `engines` block, the `requires-python` of the project, the target
  framework of the .NET project, the compiler release of the maven build
  or the `go` directive of the module. A project that asks for a version
  that has no image, such as a .NET Framework project, gets the nearest
  one that runs in a container, and the plan says which version the image
  carries and why.
- The readiness probe points at a path the application answers. A route that
  names a health check is read from the source and used by the probe, and a
  repository that serves no such route is probed on the port, because a path
  it does not answer would keep the pod from ever becoming ready.
- The port is the one the application serves. The start command of a
  project names that port (`npx serve . -l 8080`), and the port of the
  command wins over the port of the source and over the default of the
  framework, because the command is what runs. The probe, the service,
  the exposed port of the image and the live URL all follow it.
- A tool of the project stays in the image. When the start command runs a
  tool with `npx` and the tool is a development dependency, the
  development dependencies are kept, because the prune would take the
  tool away and the container would start without it.
- The modules the source requires are compared with the manifest that ships
  them. A module the manifest does not declare is named in the findings,
  because the container would exit at once and the deployment would wait for
  a rollout that never comes.
- The credential of a private repository travels with the request. It is read from a password field in the portal or from an environment variable on the
  command line, it is used for the check and for the clone, and it never
  enters the plan, the job record, the audit log or the arguments of a
  process. It is not the credential of the portal itself: the two are
  named in [the two tokens of the portal](#the-two-tokens-of-the-portal).

Check an address before anything is generated:

```bash
deploy-agent validate-repo --repo https://github.com/octocat/Hello-World
```

```text
Repository check

  provider    : github
  repository  : octocat/Hello-World
  branch      : master
  access      : yes
```

The portal offers the same check as a button next to the address field, and
the plan command takes the address directly:

```bash
deploy-agent plan \
  --repo https://github.com/octocat/Hello-World \
  --target local \
  --service hello-world \
  --output plan.json
```

For a private repository, name the environment variable that holds the token
instead of writing the token into the command:

```bash
export GITHUB_TOKEN=...
deploy-agent plan --repo https://github.com/octocat/Hello-World \
  --token-env GITHUB_TOKEN --target local --service hello-world
```

`GITHUB_TOKEN` and `GH_TOKEN` are read automatically for a GitHub address, and
`BITBUCKET_APP_PASSWORD` for a Bitbucket address. A token in the environment
is never written to a file.

In the cloud path the pipeline checks the source out through a service
connection. A GitHub source needs a GitHub service connection in the
organization, so pass its name with `--source-endpoint`. The agent reports
this in the findings of the plan instead of failing later in the pipeline.

### A repository that holds several applications

A repository may carry an API and a frontend side by side. The agent finds the
folder that holds the application it deploys, and the evidence of the plan
names it:

```text
the application is in backend/
```

The application that serves a request is the one that is deployed, and the
other one is named in the findings of the plan, so a reviewer sees the choice.
The container file copies that folder alone, and the `.dockerignore` of the
plan keeps the environment files of the repository and the other application
out of the build context. A committed `.env` is a credential that must
never reach a layer, so it stays out of the image and the operator rotates the
values it holds.

The values the application reads before it serves are named in the findings as
well:

```text
the application reads DB_HOST, DB_PASS, JWT_SECRET before it serves, so they
belong in a secret named telemedicine-backend-values in the namespace apps
```

The workload names that secret and its keys, and the operator fills the values
in. The agent never invents a credential and never copies one out of the
environment file of the repository into an artifact.

```mermaid
flowchart TD
    address["Repository address submitted by a team"]
    parser["Address parser reads the provider from the address"]
    token["Transient token of the request"]
    preflight["Pre-flight access check"]
    clone["Clone through an askpass helper"]
    detect["Stack detection"]
    artifacts["Dockerfile, pipeline and manifests"]
    refuse["Refused with a reason the operator can act on"]

    address --> parser
    parser --> preflight
    token --> preflight
    preflight -->|"readable"| clone
    preflight -->|"refused"| refuse
    clone --> detect
    detect --> artifacts
```


## The deployment paths

The agent deploys in three ways, and each way carries its own
configuration. The local path runs on the machine of the operator: it
builds the image, pushes it to a registry on the same machine and applies
the manifests to a kind cluster. The cloud path creates a pipeline in
Azure DevOps that deploys to a cluster of the cloud. The machine path
runs the container on a virtual machine that the agent reaches over SSH.

| | local path | cloud path | machine path |
| --- | --- | --- | --- |
| plan | `deploy-agent plan --target local ...` | `deploy-agent plan --target cloud ...` | `deploy-agent plan --target vm ...` |
| deploy | `deploy-agent local-deploy --plan plan.json` | `deploy-agent execute --plan plan.json --approver <name>` | `deploy-agent vm-deploy --plan plan.json --approver <name>` |
| artifacts | the container file and the manifests | the container file, the pipeline and the manifests | the container file and a compose file |
| target | the kind cluster of this machine | the cluster of the Kubernetes service connection | the virtual machine |
| registry | the registry of this machine, or none | the registry of the service connection | the registry the machine pulls from |
| configuration | `DEPLOY_AGENT_LOCAL_*` | `AZURE_DEVOPS_*` and `DEPLOY_AGENT_CLOUD_*` | `DEPLOY_AGENT_VM_*` |

No path reads the configuration of another one. The kubeconfig of the local
path cannot end up in the Kubernetes service connection of the cloud path,
and the connections of the cloud path cannot change what the local path
applies. A plan carries the path it belongs to, and every command refuses a
plan of another path:

```text
error: the plan was built for the cloud path
hint: the local path deploys a plan built with --target local. Regenerate the plan with 'deploy-agent plan --target local ...' and try again.
```

All of the paths can be configured at the same time, and the report says
what each one is ready for:

```text
  local path       : cluster kind-deploy-agent, namespace apps, registry localhost:5000, port 8080
    ready to deploy locally: yes
  cloud path       : organization my-org, project my-project, token present, connections bitbucket-cloud / acr-service-connection / kubernetes-service-connection, namespace production, context aks-production
    ready to deploy to the cloud: yes
  machine path     : host 203.0.113.10, user deploy, port 22, runtime docker, registry registry.example.com, directory /opt/deploy-agent
    ready to deploy to the machine: yes
```

The source of the application, the Bitbucket credentials, the advisory
language model and the dry run switch are shared by both paths, because
both deploy the same application for the same operator.

## Validate the whole agent locally

No cloud account, no Azure subscription, no credit card. The agent reads the
repository, builds the image, pushes it to a registry that runs on the same
machine, applies the manifests to a kind cluster and answers on a live URL.
The artifacts are the same ones the Azure DevOps pipeline would consume, so
this path exercises the real output of the generators.

| Decision | Choice | Why |
| --- | --- | --- |
| Cluster | kind on this machine | No Azure subscription. A self-hosted Azure DevOps agent runs here too, so it reaches both the cluster and the registry. |
| Image registry | Local registry on this machine | The kind nodes pull from it through the containerd mirror, and the pipeline pushes to it. |
| Source | Bitbucket Cloud, read only | The application stays where it is. The agent never writes to it. |

### 1. Install the three tools

kind and kubectl are single binaries. Docker has to be running before kind
can create a cluster.

```bash

# kind
curl -Lo ./kind https://kind.sigs.k8s.io/dl/latest/kind-linux-amd64
chmod +x ./kind
sudo mv ./kind /usr/local/bin/

# kubectl
KUBECTL_VERSION=$(curl -sL https://dl.k8s.io/release/stable.txt)
curl -LO https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl
sudo install -o root -g root -m 0755 kubectl /usr/local/bin/kubectl
```

Remove the downloaded copies from the repository directory. They are installed
in /usr/local/bin now, so the repository does not need them:

```bash
rm ./kind ./kubectl
```

Verify all three:

```bash
kind version
kubectl version --client
docker version --format '{{.Server.Version}}'
```

Expected output. The versions differ on every machine, what matters is that
all three answer:

```text
kind v0.34.0-alpha+9abdf1c7b4bad9 go1.27.4 linux/amd64
Client Version: v1.37.3
Kustomize Version: v5.8.1
29.1.3
```

### 2. The environment file

```bash
cp .env.example .env
```

Fill in the Atlassian API token and the email address of the Atlassian
account, and leave the other example values out:

```bash
BITBUCKET_WORKSPACE=oumacavin
BITBUCKET_REPOSITORY=hello-world
BITBUCKET_APP_PASSWORD=<your atlassian api token>
BITBUCKET_AUTH=bearer
BITBUCKET_USERNAME=x-bitbucket-api-token-auth
BITBUCKET_EMAIL=<your atlassian account email>
KUBERNETES_NAMESPACE=default
DEPLOY_AGENT_DRY_RUN=false
```

Check what the agent found:

```bash
deploy-agent doctor
```

```text
Deployment agent configuration report

  environment file : /home/cavin/projects/BCS/ai-deployment-agent/.env
  bitbucket cloud  : configured (workspace oumacavin, bearer authentication, default repository hello-world, token present, account email present)
  github           : no token, a public repository is read without one
  azure devops     : not configured
  azure identity    : not configured (AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_CLIENT_SECRET, AZURE_SUBSCRIPTION_ID)

  local path       : cluster kind-deploy-agent, namespace default, registry none, the image is loaded into the cluster, port 8080
    ready to deploy locally: no (no kubeconfig context was found)
  cloud path       : organization not configured, connections bitbucket-cloud / acr-service-connection / kubernetes-service-connection, namespace default
    ready to deploy to the cloud: no (AZURE_DEVOPS_ORG and AZURE_DEVOPS_PAT are missing)
  machine path     : no machine configured
    ready to deploy to the machine: no (DEPLOY_AGENT_VM_HOST is missing)
  language model   : disabled
  environment       : dev
  config store     : not configured
  portal token     : not required
  dry run          : off

  ready to plan against Bitbucket: yes
  ready to plan against any repository: yes
```

The full list of the values the agent reads is in
[.env.example](.env.example). The identity of the workload of the cloud path
reads a credential of its own from the same file, and the doctor names the
values that are missing: AZURE_TENANT_ID, AZURE_CLIENT_ID,
AZURE_CLIENT_SECRET, AZURE_SUBSCRIPTION_ID, AZURE_RESOURCE_GROUP and
AZURE_CLUSTER_NAME.

### 3. The registry and the cluster

```bash
./scripts/setup_local_registry.sh
```

```text
==> writing kind-config.yaml
==> creating the cluster kind-deploy-agent
Creating cluster "kind-deploy-agent" ...
 ✓ Ensuring node image (kindest/node:v1.37.0) 🖼️
 ✓ Preparing nodes 📦
 ✓ Writing configuration 📜
 ✓ Starting control-plane 🕹️
 ✓ Installing CNI 🔌
 ✓ Installing StorageClass 💾
Set kubectl context to "kind-kind-deploy-agent"
==> starting the registry on port 5000
==> connecting the registry to the kind network

The registry answers on localhost:5000.
```

The first run downloads the Kubernetes node image, which takes a few minutes.
The script is safe to run again. A cluster that was created without the
registry mirror cannot pull from the registry, so the script says so and
offers to recreate it.

A reboot takes the registry container and the cluster with it. The same
three steps bring them back, Docker first, and the
[runbook](docs/RUNBOOK.md#after-a-reboot) carries the exact sequence.

The name of the cluster and the name of its context are not the same. kind
names the context after the cluster, so the cluster kind-deploy-agent gives
the context kind-kind-deploy-agent. The --cluster flag of the deployment
takes the name of the cluster, and kubectl takes the name of the context.

### 4. Plan against the registry

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world \
  --target local \
  --service hello-world --namespace apps --image-repository helloworld \
  --registry localhost:5000 --registry-endpoint local-registry \
  --source-endpoint bitbucket-cloud --cluster-endpoint kubernetes-service-connection \
  --output plan.json
```

The --registry flag makes the image reference in the manifest carry the
registry host, so the cluster pulls the image that was pushed.

The names of the service connections are read from the environment, and the
plan carries them into the pipeline definition. The local path builds the
image and applies the manifests itself, so it does not need a connection to
exist: the names only matter when that pipeline runs in the cloud path.

### 5. Build, push and deploy

```bash
deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent --output job.json
```

```text
Local deployment of hello-world

  image      : localhost:5000/helloworld:20261203084223-155209
  namespace  : apps
  cluster    : kind-deploy-agent

  1. build the image: ok
  2. push the image to the registry: ok
  3. create the namespace: ok
  4. apply the manifests: ok
     deployment.apps/hello-world configured
     service/hello-world unchanged
  5. read back the memory limit: ok
     512Mi
  6. wait for the rollout: ok

The workload is running. Reach it with a port forward:

  kubectl --context kind-kind-deploy-agent port-forward service/hello-world -n apps 8080:80
  then open http://localhost:8080
```

The apply step reports one line per resource. A resource that was already in
the desired state is reported as unchanged, and that is not a failure: the
step only fails when the cluster answers with an error. The read back step
shows the memory limit the cluster really holds, so a manifest that never
reached the cluster cannot pass unnoticed.

### 6. Read the endpoint

kind has no ingress controller, so the endpoint is read through a port
forward:

```bash
kubectl --context kind-kind-deploy-agent port-forward service/hello-world -n apps 8080:80
```

The context names the cluster, so the forward reaches the cluster the
deployment wrote to and not the one kubectl happens to point at.

Then open http://localhost:8080 and the application answers:

```text
Hello from the zero-touch deployment agent
```

### 7. The observation loop

The deployment wrote a job record, so the agent can now watch the workload.
Break it first, by giving the container a memory limit it cannot live with:

```bash
python3 - <<'PY'
import json

plan = json.load(open("plan.json"))
key = "k8s/deployment.yaml"
plan["artifacts"]["manifests"][key] = plan["artifacts"]["manifests"][key].replace(
    "memory: 512Mi", "memory: 8Mi"
)
json.dump(plan, open("broken.json", "w"), indent=2)
PY

deploy-agent local-deploy --plan broken.json --cluster kind-deploy-agent --output job.json
deploy-agent observe --job job.json --plan broken.json --output job.json
```

The rollout of a broken workload never completes, so the deployment is
reported as failed and the job is still written. Use --rollout-timeout 60 to
wait less. The observation reports the out of memory finding and the
actions that would fix it:

```text
"findings": [
  {
    "signature": "out_of_memory",
    "summary": "Container hello-world-abc123 was terminated for exceeding its memory limit. The workload is restarted with the same limit, so the loop repeats."
  }
],
"remediation": [
  {"kind": "increase_memory_limit", "risk": "medium"},
  {"kind": "scale_replicas", "risk": "medium"}
]
```

The identifier of an action carries a hash, so it is never typed by hand. The
observation prints the whole command, and it can be copied as it is:

```text
  a remediation is proposed. It needs an explicit approval:
    out_of_memory-c98f39b202-increase_memory_limit
      Raise the memory limit of hello-world to 1Gi and the memory request to 512Mi. (risk medium)
      deploy-agent remediate --job job.json --plan broken.json \
        --action out_of_memory-c98f39b202-increase_memory_limit --approver "$USER"
```

A remediation runs only with an explicit approver, and the action is written
to the audit log:

```bash
deploy-agent remediate --job job.json --plan broken.json \
  --action out_of_memory-c98f39b202-increase_memory_limit --approver "$USER"
```

```text
{"event": "remediation.applied", "approver": "cavin", "kind": "increase_memory_limit"}
```

A rollout that does not finish is a failure of its own, and the agent
reads the state of the rollout as well as the state of the pods. A pod
that runs and is not ready keeps the rollout from finishing, and the phase
of a pod says nothing about that. The observation names it, and the cause
the logs carry when they carry one:

```text
"signature": "pod_not_ready"
"summary": "The pods eduvibe-app-2 run but are not ready: the readiness probe does not pass, so the rollout cannot finish."
"remediation": [
  {"kind": "relax_readiness_probe", "risk": "medium"},
  {"kind": "restart_rollout", "risk": "low"}
]
```

Two causes live in the repository and in no cluster, so the agent proposes
no change on the cluster for them:

- `loopback_listener` — the application listens on `127.0.0.1`, so the
  kubelet cannot reach it from the node and the probe never passes. The
  application has to listen on `0.0.0.0`.
- `port_mismatch` — the application listens on a port the probe does not
  check, so the probe never passes either.

The address is read from the source before the image is built as well, so
a process that binds the loopback address is named in the plan and not
only after a rollout has timed out.

The kind of the action works as well, so the hash never has to be copied:

```bash
deploy-agent remediate --job job.json --plan broken.json \
  --action increase_memory_limit --approver cavin.otieno
```

An unknown action prints the available ones instead of a traceback, and the
job record is updated in place when no --output is given.

The agent refuses to change anything while DEPLOY_AGENT_DRY_RUN is set, so
the environment file needs DEPLOY_AGENT_DRY_RUN=false before a remediation.
Run "deploy-agent doctor" to see which mode the agent is in.

The same flow deploys a second sample, a service on ASP.NET Core, with a
different artifact set. It is in
[The second example, a service on ASP.NET Core](#the-second-example-a-service-on-aspnet-core).

### 8. What Azure DevOps adds

Nothing in the agent changes. The Azure DevOps leg uses the same plan, the
same artifacts and the same observation loop:

- The project and the three service connections are created by the agent,
  with the token scopes and the variables in the
  [runbook](docs/RUNBOOK.md#azure-devops-setup).
- The Docker Registry service connection points at http://localhost:5000,
  because a self-hosted agent runs on the machine that holds the cluster.
- The Kubernetes service connection carries the kubeconfig of the same
  cluster.
- The pipeline definition is published to the workspace repository, and the
  pipeline is created and queued under an approval.

A hosted Azure DevOps agent cannot reach a kind cluster on a laptop, so the
self-hosted agent is what makes this path work from the cloud side.

## The second example, a service on ASP.NET Core

The walkthrough above deploys `oumacavin/hello-world`, a service on Node.js.
The second sample is `oumacavin/catalog-service`, a catalogue service on
ASP.NET Core, and the same commands deploy it. The difference is in the
artifacts: a compiled language brings a build stage, a published assembly
and a runtime image that is not the one that builds.

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/catalog-service \
  --target local --service catalog-service --namespace apps \
  --image-repository catalog-service --registry localhost:5000 \
  --output plan.json
```

The agent reads the project file and nothing else. The stack it reports and
the evidence behind it are:

```text
stack   : dotnet dotnet net9.0
evidence: ['catalogservice.csproj']
base    : mcr.microsoft.com/dotnet/sdk:9.0
start   : dotnet CatalogService.dll
port    : 8080
findings: []
```

The start command names the assembly the project file builds, so the image
never starts a file the project does not have. The plan of the local path
carries no finding about the address: the local path has no ingress
controller, so the agent opens the tunnel to the workload itself and hands
over the address that answers.

The container file the agent writes is a multi stage build, and the runtime
stage runs as the account of the image, not as root:

```text
# Generated by the zero-touch deployment agent. Review before merge.
FROM mcr.microsoft.com/dotnet/sdk:9.0 AS build
WORKDIR /src
COPY . .
RUN dotnet publish -c Release -o /app

FROM mcr.microsoft.com/dotnet/aspnet:9.0 AS runtime
ENV PORT=8080
ENV ASPNETCORE_URLS=http://+:8080
WORKDIR /app
COPY --from=build /app/ ./
USER app
EXPOSE 8080
CMD ["sh", "-c", "dotnet CatalogService.dll"]
```

The plan carries two manifests and no ingress, because an ingress without a
host rule would serve nothing. The deployment, the observation and the
verification are the same commands as for the first example:

```bash
deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent --output job.json
deploy-agent observe --job job.json --plan plan.json --output job.json
deploy-agent verify --plan plan.json --url http://localhost:8080/
```

The application answers on three addresses, and the probes of the manifest
use the first one:

```text
/            {"service":"catalog-service","language":"dotnet","message":"Hello from the zero-touch deployment agent"}
/health      {"status":"healthy"}
/api/catalog [{"sku":"SKU-1001","name":"Blue widget","price":9.50}]
```

The artifacts of this application live in the workspace repository in a
folder of their own, so the two applications never overwrite each other:

```mermaid
flowchart TD
    WS[("deployment-workspace")]
    WS --> SVC["a folder per application"]
    SVC --> DOCKER["Dockerfile"]
    SVC --> PIPE["azure-pipelines.yaml"]
    SVC --> K8S["k8s"]
    K8S --> DEPLOY["deployment.yaml"]
    K8S --> SERVICE["service.yaml"]
    K8S --> INGRESS["ingress.yaml - only when the plan asks for a host"]
```

## The portal

The portal is the same agent behind a form. It is started on the machine of
the operator and it listens on the loopback interface by default:

```bash
deploy-agent serve --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in a browser. The health endpoint answers at
`/api/health`, and it stays open even when the portal asks for a token.

The button in the header switches the colours of the page between the dark
theme and the light one. The choice is kept in the browser, so the page
opens in the colours it was left in, and it is applied before the page is
painted, so it never flashes in the colours of the other theme.

The header carries the **Portal token** field. It is the credential of the
browser itself, not a credential of the application: it opens the API of
the agent and it has nothing to do with the repository. It stays empty
while the portal listens on the loopback interface alone.

The page opens on the history. Every deployment the agent made is a row with
its state, who approved it, how long it took and whether the address
answers. The history is read from the ledger, so it survives a restart of
the portal, and a deployment of it is repeated with one click.

The form below it starts with the source of the deployment, because the
settings of a deployment mean nothing before it is made. The source is a
repository the agent connects to, a folder on this machine, or a deployment
the agent already made, and the form carries the fields of that source
alone.

The form carries three groups of input, and the plan panel answers with the
stack the agent found and the findings that tell you what is still missing.

| Group | Field | What it is | Why the agent needs it | Sample |
| --- | --- | --- | --- | --- |
| the repository | Repository URL | the address of the application repository | the agent clones it to read the stack, the start command and the health route of the application | `https://bitbucket.org/oumacavin/catalog-service` |
| | Provider | leave it on "read from the address" | a Bitbucket address is read by the Bitbucket connector and a GitHub address by the GitHub connector | `bitbucket` |
| | Branch | leave it empty and the branch the repository publishes is used | the plan describes that branch, so the image and the manifests match the code that is deployed | `main` |
| | Repository token | only for a private repository, never stored in the plan or in the browser | it reads the repository, and it is used for the check and the clone alone | empty, the credential of the environment file is used |
| | Service name | the name of the workload, empty takes the name of the repository | Kubernetes names the deployment, the service and the image repository after it | empty, which is `catalog-service` for this repository |
| the target cluster | Kubeconfig | the path of the kubeconfig of the cluster | kubectl needs it to reach the cluster; it is a path, never a credential | `/home/cavin/.kube/config` |
| | Kubeconfig context | the context of that kubeconfig | a kubeconfig holds several clusters, and the context says which one is the target | `kind-kind-deploy-agent` |
| | Cluster connection | the name of the Kubernetes service connection of the cloud path | only the cloud path: the manifest task applies through it | `kubernetes-service-connection` |
| the connection parameters | Bitbucket connection | the name of the service connection that reads the source | only the cloud path: the pipeline checks the source out through it | `bitbucket-cloud` |
| | Registry connection | the name of the service connection of the registry | only the cloud path: the Docker task logs in through it | `acr-service-connection` |
| | Registry | the host the target pulls the image from | the manifest carries that host, so the cluster pulls exactly the image that was pushed | `localhost:5000` |
| | Image repository | the name of the image | it is the name the registry holds and the cluster pulls | `catalog-service` |
| | Namespace | the namespace of the deployment, the one of the path when it is empty | the manifests are applied in it | empty, which is `apps` on the local path |
| | Container port | leave it empty and the port is read from the code | the probe, the service and the live URL need the port the application listens on | empty, which is `8080` for this service |
| | Public host | the host the live URL carries | it becomes the host of the ingress | `app.example.com` on the cloud path |
| | Workspace repository, Workspace folder | where the generated artifacts are published | Azure DevOps reads the pipeline definition from that repository, and every application gets a folder of its own | `oumacavin/deployment-workspace`, `catalog-service` |
Both names of a deployment may be left alone: an empty namespace takes the
namespace of the path (`apps` on the local path), and an empty service name
takes the name of the repository. The same pair of names is always the same
workload, so a second deployment of the same application updates it instead
of creating a second one.

Press **Check repository** before generating a plan: it answers whether the
address may be read, which provider holds it and which branch it publishes,
without generating anything.

**Generate plan** returns the detected stack, the findings and the plan. A
field the form leaves empty falls back to the profile of the path, the same
way the command line falls back, so the plan of the portal and the plan of
the command line are the same plan.

The two buttons under the plan need the approver name, and the deployment is
refused without one: the name is the record of who accepted the change. The
button follows the path of the plan: **Deploy to the local cluster** builds the image,
pushes it to the registry and applies the manifests on the machine that runs
the portal, and **Execute pipeline** creates the pipeline of the cloud path
and runs it. **Observe cluster** reads the workload and lists the findings
with the actions that would fix them, in the **Findings** tab of the same
panel, without touching the result of the deployment.

A deployment runs in the background, so the panel shows it while it happens
and the browser never waits for it. The **The deployment in progress**
view carries the state of the run and the time it takes in its head, the
phases of the run under it and the log of it at the bottom. Every phase
shows how long it took, a check when it worked, a spinner while it runs and
a cross when it did not, and the log carries the time of every line, so a
reader follows the deployment as it happens. The result of the deployment
takes the place of the progress when the run is over, and a deployment that
failed keeps the reason of it in the phases that failed and in the log.

### The panels

The page carries three panels: the history, the form of a new deployment
and the deployment of the page. A tab appears when the panel behind it has
content, and a panel appears when the thing it depends on exists, so the
reader never meets an empty box.

**Deployments** holds the history of the agent. Every deployment is a row:
the service, the state, the branch, the commit, the approver, the duration
and the address with the answer of the probe. The commit is the hash and the
subject of the commit the agent deployed, so the row says which code went
out and not only which branch it came from. A row opens into the build, the
events of the cluster and the findings, and **Deploy again** puts the
inputs of that deployment back in the form. The filters narrow the history
to one service, one path or one state, and the filter of the states offers
the states the agent writes and no other: the agent publishes them, so the
two cannot disagree. A deployment that is under way is written to the
history as it runs, so a reader who looks for a running deployment finds
it and not a gap. A filter that matches nothing says what it looked for.
The **Issues** tab of the same
panel holds the findings of the services, and it appears when a service has
one.

**New deployment** holds the choices of the deployment. The **source** is
the first one: a repository the agent connects to, a folder on this machine
or a deployment the agent already made, and the form carries the fields of
that source alone. The **Deployment path** is the next one: it decides
which fields the rest of the form carries, because a machine holds no
pipeline and no kubeconfig and a kind cluster needs no service connection.
The **Repository changes**
field says where a change of the source lands, and the **Agent prompts**
part of the panel holds the prompts the advisory model is given. They
are reviewed code, and they are shown here so a developer sees how the
agent is told to answer before the agent answers. The model reviews a
plan against the rules of the agent and explains a failure, and
nothing else: it never selects a remediation, never writes an artifact
and never receives a credential. The model is optional, and the agent
plans, deploys, observes and remediates without it.

Under the prompts, the operator may add an instruction to the advisory
step of that deployment. It travels with the plan, so the same
repository and the same inputs generate the same advice, and it
reaches the model wherever the model speaks about that deployment.

The deployment of the page appears with its plan, and it names itself:
the service, the path and the namespace. Its tabs are the views of that one
deployment, and each one appears only when it has content. The panel of the
deployment carries the progress of a run that is under way, and the result of
it when the run is over: the two are the same panel, because they are the
same object seen at two moments of its life.

The **Plan** tab holds the reviewable record of what the agent intends to do: the
identity of the plan (`59d5e4ecb169`), the path it belongs to (`local`), the
stack it found (`dotnet`, `net9.0`, `dotnet CatalogService.dll`, the base
image `mcr.microsoft.com/dotnet/sdk:9.0`) and the findings that still stand
in the way. Every decision in it carries its evidence, so a reviewer can
audit the plan without reading the code.

The **Next step** tab holds the steps that would fix the open findings,
ranked by the advisory model, the most confident one first. The agent builds
the list and the model only reorders it, so a step the agent does not know is
never carried. A click runs the step under the approval of the approver name:
a step that acts on the cluster is applied through the same allowlist and the
same approval as any other remediation, a step that creates the secret of the
startup values opens the panel that asks for them, and a step that changes
the repository runs the command in a checkout of the source, under the
approval of the approver of the change.

The **Changes** tab holds where a change of the source lands:
the working copy on this machine, a branch of the remote repository, or
both. The panel names the target of the deployment, asks for the
approver of the change, runs the command of a step in the checkout of the
source and shows the diff of the change. The command never runs in a
cluster, and the tree of the operator is never touched: the agent works
in a copy of the source under its own folder, and the image of the next
deployment is built from that copy.

The **Values** tab holds the values the application reads before
it serves, one field for each of them. The agent cannot invent a credential,
so it names the values and the operator supplies them. They reach the cluster
as a secret of the namespace and nowhere else: they are not written into the
plan, the job record, the audit log or the arguments of a process. The panel
also reads a file of `KEY=value` lines in the browser, so an operator who
already has an environment file does not type the values again.

The panel also carries the identity of the workload when the plan names a
value that lives in Azure Key Vault. **Create the Azure identity** writes
the managed identity, the federated credential that makes it trust the
cluster and the role that lets it read the vault, under the approver of
the identity. The panel appears with the plan that needs it and not
before, and the identity is created once and can be created again.

**Download the template** writes that file for the operator. The template
names every value the application reads, holds no value at all, and says
what the rules of the file are, so it can be handed to whoever fills it in
without handing out a credential. The command line writes the same file:

```bash
deploy-agent secret-template --plan plan.json --output values.env
```

The result of the deployment sits in the panel that holds the button that
started it, under the title of the deployment, and the record of the job is
one click away. The **Findings** tab is the other reading of the same
workload: it holds the observation, what failed, the lines that prove it,
and the actions that would fix it. The tab appears when the operator has
asked for the observation, and neither reading takes the place of the other.
The observation reads the workload as it is now, and the outcome of the
deployment is what happened before, so the panel says how the two fit
together: a deployment that failed while it waited and a workload that runs
now, is ready and has rolled out, is a workload that recovered on its own,
and the panel says so instead of leaving the reader with a failure above and
a quiet observation below. A workload that runs but did not roll out did
not recover, and the panel says that too: the number of the replicas that
are ready, and the number that were updated. A deployment that succeeded
is read the other way round: the panel says the deployment succeeded and
the workload runs now, with the replicas that are ready.
The agent may propose only
six of them, and each one waits for an approval that names the person who
accepted it: roll the deployment back, restart its pods, raise the replicas,
raise the memory limit, relax the readiness probe, recreate the pull secret.
A job that deployed cleanly carries `deployed`, the live URL
(`http://localhost:8080`) and the command of the port forward that reaches
it; a job that failed carries the finding, its evidence and the action that
would fix it.

The **Issues** tab holds the findings of the deployments of a service, grouped by
the service. A finding that repeats is a problem of the service and not of
one run, so the panel counts it and says where the change that fixes it
lives: on the cluster or in the repository.

The rules the model reads live in the package, next to the code that
applies them, so a change of the code and a change of the rules travel
together:

| Document | What it holds |
| --- | --- |
| `src/deploy_agent/knowledge/SKILL.md` | the procedure, from a repository to a container image, a pipeline and manifests |
| `src/deploy_agent/knowledge/stack-detection.md` | the facts to read per stack, the base images, the dependency check |
| `src/deploy_agent/knowledge/artifact-rules.md` | the contract of the container file, the pipeline, the manifests and the build context |
| `src/deploy_agent/knowledge/verification.md` | the checks, the reproduce comparison and how to prove a deployment |

### The readings, the decisions and the failures

Every reading of the portal is packaged, so a reader sees the decision
before the words of it.

**The colours of the decisions.** The agent decides in a few ways and every
decision has a colour: a thing that worked is green, a thing that is under
way is amber, a thing that failed is red, a thing the agent proposes is
blue, and a thing it does not know yet is grey. The state of a deployment,
the severity of a finding, the confidence of a step, the risk of an action
and the kind of a failure each carry their own colour, and a badge names
them beside the text.

**The progress of a run.** The steps of a deployment are read as a line of
progress: the bar says how many steps succeeded, and every step is one
event with a dot of the colour of its own outcome, so a reader sees where
the deployment stopped.

**The failures.** A failure is never a bare status code and never a stack
trace in the terminal alone. The agent answers with a package: the kind of
the failure, the reason of it, and what to do about it. The portal shows it
where the thing that failed would have been, so a plan that could not be
built is reported under the form that asked for it.

```text
The repository could not be read                              [REPOSITORY]

the agent could not read the repository: github clone failed: warning:
Could not find remote branch main to clone.

WHAT TO DO

Check the address of the repository, the branch it publishes and the token
of the repository. A private repository needs a token with the read scope,
and the branch has to exist on the remote.
```

The detail of the failure stays behind a toggle, for the reader who wants
the raw output, and it carries no credential: it is redacted before it
leaves the agent.

Ask the model about any plan at any time:

```bash
deploy-agent guidance --plan plan.json
```

The answer is advisory: it changes no artifact, no finding and no cluster.

The [runbook](docs/RUNBOOK.md#the-panels-of-the-page) lists every field of the
panels, why the agent needs it, and a sample value for every one of them,
together with a worked example of a filled form, the plan it returned and the
record of the deployment. It also explains the **Deployment path** field and
carries a filled form for each of the three paths, so a form that only names
a repository and a target is enough to deploy.

## The history of the deployments

Every deployment is written to the ledger when it changes, so the history
survives the process that ran it. The ledger is an append-only file with one
line per change, and the line holds the state of the workload and the inputs
of the plan. It holds no value of the application and no credential.

```bash
deploy-agent deployments
deploy-agent deployments --service catalog-service --target local
deploy-agent deployment-show --id 08faedca2fdb
```

The command line and the portal read the same file, and
`DEPLOY_AGENT_DEPLOYMENT_LEDGER` chooses it. It defaults to
`state/deployments.jsonl` next to the command.

The trail of the decisions of the agent lives in its own file next to the
history: the approvals, the calls of the model and the remediation that
was applied. `DEPLOY_AGENT_AUDIT_LOG` chooses it, and it defaults to
`audit/agent.log`. It holds no value of the application and no
credential.

A branch of the repository can hold an environment of its own: its own
namespace, its own address and its own image. The production environment
stays untouched while the branch is tested, and the deployment of the
environment is a deployment of its own with an approval of its own.

```bash
deploy-agent environment --plan plan.json --branch agent/20260714-abc123
deploy-agent local-deploy --plan environment-plan.json
```

## The values the application reads

An application that reads a value from its environment before it serves needs
that value in the cluster. The plan names it, and the agent never invents one
and never copies one out of the repository.

The names come from the repository itself, and the mechanism is the same for
every stack the agent deploys: `process.env.X` in Node and TypeScript,
`os.environ` and `os.getenv` in Python, `System.getenv` in Java and Kotlin,
`os.Getenv` in Go and `Environment.GetEnvironmentVariable` in .NET. A Go
service that reads `DATABASE_URL` is planned the same way as a Node service
that reads `SUPABASE_URL`.

The secret that holds them is named after the workload, `tour-values` for
the workload `tour`, and the workload reads it with `optional: true`, so a
workload that starts without a value reports the missing value itself instead
of never starting.

Ask what the application reads:

```bash
deploy-agent secret-show --plan plan.json
```

```text
The application reads these values before it serves:

  RESEND_API_KEY
  STRIPE_SECRET_KEY
  STRIPE_WEBHOOK_SECRET
  SUPABASE_SERVICE_KEY
  SUPABASE_URL

They belong in the secret tour-values in the namespace apps-tour.

Create it with:
  deploy-agent secret-set --plan plan.json
```

The values are asked for with a hidden input, or read from a file that holds
`KEY=value` lines:

```bash
deploy-agent secret-set --plan plan.json --values-file values.env --approver cavin.otieno
```

In the portal the same file fills the fields of the panel of the values.
Choosing the file is the whole of the upload: the file is read in the
browser, it never leaves it, and it fills the field of every value it names.
The panel says what the file filled and what it did not carry, and a name the
plan does not carry becomes a field of its own, because the application may
read a value the detector could not see. Nothing is sent yet: the values
reach the cluster when the secret is created, under the approver of the
panel.

The input is hidden, so a value never appears on the screen of the operator
and never in the arguments of a process. The values reach the namespace of
the deployment and nowhere else: the plan, the job record and the audit log
carry the names of the keys and not their values.

A value that is still missing is named in the report, and a second run
updates the secret. The secret is rendered first and applied afterwards, so a
secret that is already there is updated and never refused.

A value the detector cannot see, because the application reads it in a way no
pattern matches, is still a value the application reads. The operator names it,
and the workload reads it too: the declaration is an input of the plan, so the
plan file carries it, the manifests carry it and the same repository with the
same inputs generates the same artifacts.

```text
$ deploy-agent secret-set --plan plan.json --values-file values.env --approver cavin.otieno
The plan now reads these values, and the workload reads them:
  SENTRY_DSN
Deploy again, so the workload picks them up. The plan file holds the declaration.
```

The portal has the same door: **Add a value** adds a row for a value the plan
does not name, and the panel says what the declaration changed.

A container reads the values of a secret when it starts, so the pods that are
running keep the old ones. The workload is restarted as part of the same
approved change, and the report says so:

```text
The secret tour-values holds the 5 values the application reads, in the
namespace apps-tour.
The workload was restarted, so its pods read the values now.
```

The secret belongs to the cluster of the path of the plan: the cluster of the
local path for a plan of the local path, and the cluster of the cloud path for
a plan of the cloud path. The cloud path reaches its cluster through the
pipeline, so it needs a kubeconfig of that cluster to hold the values. The
machine path has no cluster at all: its values are read from the environment
of the machine.

### A value that lives in Azure Key Vault

A value the application reads does not have to be typed. When it lives in
Azure Key Vault, the operator names the place of it and the cluster syncs
it with the Key Vault CSI driver, so the value never reaches the browser,
the plan, the ledger, the audit log or the machine of the operator.

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/tour --target cloud --keyvault-reference STRIPE_SECRET_KEY=tour-vault.vault.azure.net/stripe-secret
```

The reference names the value the application reads, the vault, the secret
inside it and, optionally, the version of that secret. The manifests carry
a SecretProviderClass for it, the driver syncs the secret into the
namespace, and the workload reads it from the secret the driver wrote. The
values that do not come from the vault keep their own secret, and the panel
of the values asks for those alone.

The reference belongs to the cloud path: the local and machine paths carry
no driver, so a reference there is refused while the plan is written. The
cluster needs the Key Vault CSI driver and a workload identity, and the
plan says so when the identity of a reference is not named.

The plan checks the driver, because the agent does not install it: the
plan says that the cluster carries it, or that it carries no
SecretProviderClass and the values of the vault will not arrive. The
observation reads the secrets of the namespace, and it names every value
the workload did not receive: a value of the operator that the secret does
not carry, and a value of the vault that the driver did not sync.

Rotation has two owners. A value of the operator is rotated by running the
secret command again: the secret is rendered and applied, so it is updated
and never refused, and the workload is restarted by the same approved
change. A value of the vault is refreshed by the driver, which polls the
vault on the schedule of its installation; the agent reads the time of the
last sync out of the status of the pod and reports it, and it never
schedules a rotation of its own.

### The identity that reads the vault

A value that lives in the vault needs an identity that the cluster trusts.
The agent creates the objects that make it work, under an approval of its
own:

```bash
# the dry run names the objects and writes nothing
deploy-agent azure-identity --plan plan.json --dry-run

# the step itself
deploy-agent azure-identity --plan plan.json --approver "Cavin Otieno"
```

The step writes three objects in Azure Resource Manager:

- the user-assigned managed identity, named after the service;
- the federated identity credential, which makes that identity trust the
  issuer of the AKS for one subject only:
  `system:serviceaccount:<namespace>:<service>-identity`;
- the role assignment that gives the identity the Key Vault Secrets User
  role on the vault, and on nothing else.

Every one of them is written with a call that creates or reads, so the step
runs again without changing what is already there and without a second role
assignment. The name of the assignment is derived from the principal, the
role and the scope, so it is the same name on every run.

The plan is rendered again afterwards. The manifests carry the service
account of the workload, the pod runs as it and names the client id of the
identity, and the driver reads the vault with that identity. Publish the
artifacts and deploy, and the pod runs as the service account.

The step is not part of the deployment. It has its own approval, and the
portal asks for the name of the person who accepted it in the panel of the
values, next to the values the application reads.

The credential of the agent is read from the environment: AZURE_TENANT_ID,
AZURE_CLIENT_ID, AZURE_CLIENT_SECRET, AZURE_SUBSCRIPTION_ID,
AZURE_RESOURCE_GROUP and AZURE_CLUSTER_NAME. It never reaches the plan,
the artifacts, the job record, the ledger or the audit log, and its secret
travels in the body of the token request and never in the address of one.

The cluster needs its OIDC issuer on, because a cluster that signs no token
cannot be trusted by an identity. The agent says so instead of creating an
identity that could never be used:

```bash
az aks update --resource-group <group> --name <cluster> --enable-oidc-issuer
```

## The recommended next step

When a plan or a deployment carries an open finding, the agent builds the
steps that would fix it and the advisory model ranks them. The most confident
step is first, and the confidence is part of the answer:

```text
[high] create the secret tour-values with the values the application reads
  changes  : the values the application reads
  reason   : the application reads these values before it serves, and the workload names the secret
  values   : RESEND_API_KEY, STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, SUPABASE_SERVICE_KEY, SUPABASE_URL

[high] declare @supabase/supabase-js in the manifest of the application and build the image again
  changes  : the repository of the application
  reason   : the source requires it and the manifest does not declare it, so the container exits at once
  command  : npm install @supabase/supabase-js --save
```

The model may only reorder the list the agent built. A step it names that the
agent does not know is dropped, and the confidence it gives is kept, so the
answer carries a ranking and never a command of the model.

In the portal the same list stands in the panel of the recommended next step,
and a click runs the step under the approval of the approver name. The
portal refreshes the list after every action that can carry a finding: a
plan, a deployment and an observation.

A step of the cluster is applied to the cluster the deployment went to, not to
the cluster kubectl selects by default. A step of the secret opens the panel
that asks for the values, and it opens it without taking away what the
operator has already written: the values stay in their fields while the
recommendation is read, and they are cleared only when the secret is
created, because they are used once. A step of the repository runs the command in a
checkout of the source, under the approval of the approver of the change, and
a step that has no command to run shows the advice alone.

## A change in the repository

A finding whose cause is in the source is fixed by a change of the
repository, and the agent offers the step that makes it. The command runs
in a checkout of the source **on the machine that runs the agent** and
never in a cluster: the cluster runs the image, and the image is built
from the source. The change reaches the workload on the next
deployment, when the image is built again from the checkout.

```bash
deploy-agent repository-step --plan plan.json --step declare:helmet --approver cavin.otieno
```

```text
npm install helmet --save
The change:
 package-lock.json | 853 ++++++++++++++++++++++++++++++++++++++++++++++++++++++
 package.json      |   9 +-
 2 files changed, 860 insertions(+), 2 deletions(-)
The change lands in the target local.
A person commits and pushes it. The next deployment builds the image from this checkout.
```

The name of the module is checked before it reaches a command line, and
the command is rebuilt by the agent from that name, so a step the model
named never carries a command of its own. The tree of the operator is
never touched: the agent works in a copy of the source under its own
folder.

### Where the change lands

Where the change lands is a setting of the operator, and the plan may
name a target of its own.

| Target | The change lands |
| --- | --- |
| `local` | in the working copy on this machine; a person commits and pushes it |
| `remote` | in a branch of the repository, pushed for the review of the diff |
| `both` | in the working copy and in the branch, from the same working copy |

```bash
DEPLOY_AGENT_REPOSITORY_CHANGE_TARGET=both
DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED=true
```

A target that the enabled modes do not allow is refused when the agent
starts, so a change never lands nowhere and never lands where nobody
asked for it. A mode that is not enabled is refused when the change
needs it, and the answer names the setting to change.

The two modes are needed for two different things. The command of a step
runs in the working copy of the machine, so the local mode is needed
whatever the target is. A branch of the remote repository is needed to
publish a change, so the remote mode is needed for the targets `remote`
and `both`. A plan may name a target the configuration does not, and the
modes still decide where the change lands.

The approval of a change is not the approval of a deployment. A change
needs the name of the person who accepted it, and that name is written
to the audit trail with the command that ran.

```text
repository.step_applied  approver=cavin.otieno  command=npm install helmet --save
```

A branch of the remote repository is pushed with the credential of the
repository, and the credential never reaches the arguments of a
process: it travels through the environment and a helper of git. A
remote that is a folder of the machine, or an address that ssh reads,
needs no credential at all.

The portal has the same door in the panel **Changes in the repository**:
it names the target, it asks for the approver of the change, it runs
the command under that approval and it shows the diff of the change.

## The live URL

A deployment is only done when the application answers. The agent waits for
it, and the address it hands over works at the moment it hands it over:

- The **local path** opens the tunnel to the service itself, so the address
  is live when the command ends. The tunnel runs until it is stopped, and
  the command that stops it is printed.
- The **cloud path** waits for the run to complete and then for the address
  of the ingress to answer.
- The **machine path** waits for the container to answer on its port.

When the application does not answer, the agent says so and names the
reason. It never hands over an address that does not work, and the
verification of a deployment checks the same address.

```text
The application answers at http://localhost:8080
```

## A public address with ngrok

The address of a local deployment is `http://localhost:8080`, and only the
machine of the operator can open it. An ngrok tunnel carries the same port
to the internet.

Install ngrok once. The install needs no root when the binary goes into the
home directory:

```bash
curl -s https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-amd64.zip -o /tmp/ngrok.zip
unzip -q /tmp/ngrok.zip -d "$HOME/.local/bin" && chmod +x "$HOME/.local/bin/ngrok"
export PATH="$HOME/.local/bin:$PATH"
```

Put the last line in the shell profile, so the binary stays on the PATH. A
system wide install is the same download with root:

```bash
sudo unzip -q /tmp/ngrok.zip -d /usr/local/bin
```

Give ngrok a token. It is a credential, so it lives in the configuration of
ngrok or in the environment, never in the repository:

```bash
ngrok config add-authtoken <your token>
```

Then open the tunnel:

```bash
./scripts/setup_ngrok.sh
```

The agent reads the address ngrok publishes and hands it over when the
application answers on it, so the deployment ends with an address a
colleague can open. `deploy-agent public-url` prints it at any time, and
`./scripts/setup_ngrok.sh --stop` closes the tunnel. The
[runbook](docs/RUNBOOK.md#a-public-address-with-ngrok) has the whole flow,
the caveats and what to do when the binary is not found.

## The virtual machine path

A virtual machine is the third target. The agent builds the image, pushes
it to a registry the machine can pull from, copies a compose file to the
machine and starts the container there:

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world --target vm \
  --service hello-world --registry registry.example.com --output plan.json

deploy-agent vm-deploy --plan plan.json --approver cavin.otieno --output job.json
```

The machine is described by its own profile, so it never reads the
configuration of the cluster paths:

```bash
DEPLOY_AGENT_VM_HOST=203.0.113.10
DEPLOY_AGENT_VM_USER=deploy
DEPLOY_AGENT_VM_IDENTITY_FILE=/root/.ssh/id_ed25519
DEPLOY_AGENT_VM_REGISTRY=registry.example.com
DEPLOY_AGENT_VM_DIRECTORY=/opt/deploy-agent
```

The credential is the private key of the operator, and only its path is
configured, so no secret ever reaches a command line. The registry is not
optional: the agent builds the image, pushes it to that registry, copies
the compose file to the machine and starts the container, so the machine
pulls the image that was pushed. The command prints every step before it
runs it, and `--dry-run` prints them without touching the machine.

## The origin of a failure

The observation of a workload does more than count the restarts. The logs
of a failing container carry the place the failure starts, and the agent
reads that place in the source of the application:

```text
main.py:42
   40 def handler(request):
   41     payload = read(request)
   42     raise ValueError("boom")
```

The code around it is attached to the finding, and the advisory step names
the change that would fix the failure. The agent never edits the source of
the application: it proposes, and a person applies.

A cause that lives in the repository gets no proposal at all. A container
that exits because the image does not carry a module comes back with the
same image after a restart, so the agent says where the change belongs and
proposes nothing on the cluster:

```text
missing_module
  The application requires the module @supabase/supabase-js, and the image
  does not carry it. The change is in the repository: declare the module in
  the manifest and build the image again. No change on the cluster can fix
  it, so the agent proposes none.
```

A failure the agent did not expect reaches the operator in words. The reason
is shown under the buttons that started the deployment, the history keeps the
attempt with the reason of it, and the detail is in the log of the portal.
The reason carries no credential: it is redacted before it leaves the agent.

## The verification of a deployment

A deployment is not finished when the pods are running. It is finished when
the workload answers and when the artifacts that were committed are the
artifacts the agent generates from the repository again. The agent checks
both and reports what it found:

```bash
deploy-agent verify --plan plan.json --destination ../deployment-workspace \
  --url http://localhost:8080/
```

```text
Verification of the deployment

  ok   the artifacts of the plan pass the conformance checks
       no deviation was found
  ok   the repository reproduces the plan
       every artifact is generated again
  ok   the stack is detected the same way
       dotnet dotnet net9.0
  ok   the findings of the plan are the same
       the two runs report the same findings
  ok   the committed files are the artifacts of the plan
       ../deployment-workspace/catalog-service holds the artifacts of the plan
  ok   the workload answers
       http://localhost:8080/ answered with 200
       - {"service":"catalog-service","language":"dotnet","message":"Hello from the zero-touch deployment agent"}

The deployment verified.
```

The check that the repository reproduces the plan builds the plan a second
time from a fresh clone of the repository and compares every artifact with
the first one. The image tag is left out of the comparison, because it
carries the time of the plan and is the identity of a deployment rather than
a part of the result.

The command exits with a non-zero code when a check fails, so it can be the
gate of a pipeline of its own.

## The advisory language model

The prompts of the agent are reviewed code in `src/deploy_agent/prompts.py`,
and the portal shows them in the panel of the deployment settings, so a
developer sees how the agent is told to answer before the agent answers.

The provider of the model is a choice, and every provider speaks its own
protocol, so the agent implements the request of each one it names:

| Provider | What it is | What it needs |
| --- | --- | --- |
| `azure` | Azure OpenAI, with the deployment in the path of the request | the key, the endpoint, the deployment and the api version |
| `openai` | OpenAI and every service that speaks its protocol | the key and the model |
| `anthropic` | Claude, through the Messages API | the key and the model |
| `gemini` | Google Gemini, through the generateContent API | the key and the model |
| `ollama` | a model that runs on the machine of the operator | the model; it needs no key |
| `disabled` | no model at all | nothing |

The provider is chosen in the environment file of the agent, and nowhere
else: `LLM_PROVIDER` names it, and the portal has no control over it, the
same way it has no control over the cluster or over a credential. The portal
names the provider that is configured, and the command line reports whether
it can be called:

```bash
deploy-agent doctor
deploy-agent model-check
```

Every advisory call is written to the trail with the version of the prompts
that answered and the tokens the call cost, so two answers can be told
apart and the price of the advisory step can be read out of the record of a
deployment:

```json
{
  "event": "model.guidance",
  "plan_id": "59d5e4ecb169",
  "prompt_version": "674d4e348590",
  "usage": {
    "provider": "azure",
    "model": "gpt-4.1",
    "prompt_tokens": 2140,
    "completion_tokens": 312,
    "total_tokens": 2452
  },
  "answered": true
}
```

The version of the prompts is a digest of their text, so a change of any
prompt changes the version. The job record carries it too, so the advice of
a deployment can be compared with the advice of the next one.

### An instruction of your own

The predefined prompts never change, and a deployment may carry an
instruction of its own. It is an input of the plan, so the same
repository and the same inputs generate the same advice, and it reaches
the model wherever the model speaks about that deployment: the review of
the plan, the ranking of the next step and the explanation of a
failure.

```bash
deploy-agent prompt-add --plan plan.json --text "always name the health route in the review"
```

The plan file carries the instruction, and the portal writes it from the
field **Instruction for the model** in the panel of the deployment
settings:

```bash
deploy-agent prompt-show --plan plan.json
```

The instruction is advice and nothing more: it changes no artifact, no
finding and no cluster, and it is never a command.

The agent works without a language model. Every artifact it produces comes
from the deterministic templates, and every cluster change comes from an
allowlisted command that a named person approved. A model is optional and
advisory: it explains a failure in plain language and nothing else. It never
selects a remediation, never writes a Dockerfile, a pipeline or a manifest,
and never receives a credential.

Turn it on with an endpoint that speaks the OpenAI protocol. Azure OpenAI
qualifies, with the deployment in the path of the request and the api version
in the query:

```bash
LLM_PROVIDER=azure
AZURE_OPENAI_API_BASE=https://your-resource.openai.azure.com
AZURE_OPENAI_API_KEY=your-api-key
AZURE_OPENAI_API_VERSION=2025-01-01-preview
AZURE_OPENAI_DEPLOYMENT_NAME=gpt-4.1
```

The agent also reads CHAT_ENDPOINT, CHAT_KEY, CHAT_DEPLOYMENT, CHAT_VERSION
and CHAT_MODEL, because the same resource is often described by both sets of
names. The generic LLM_ values win over them.

The provider is detected from the endpoint when LLM_PROVIDER is not set, and
LLM_PROVIDER=disabled switches the model off. The report says what the agent
found:

```text
  language model   : azure, deployment gpt-4.1, ready
```

An environment file copied from `.env.example` needs no change: the four
values are read as they are, the provider is detected from the endpoint, and
the line that switches the model off is a comment in the example.

A live call proves that the key, the endpoint, the deployment and the api
version answer, before a cluster exists:

```bash
deploy-agent model-check
```

```text
  language model   : azure, deployment gpt-4.1
  endpoint         : https://your-resource.openai.azure.com
  the endpoint answered: ok
```

The probe carries a fixed prompt and nothing else: no repository content, no
cluster data and no credential in the output. It exits with a non-zero
status when the endpoint does not answer.

When the model is switched off, misconfigured or silent, the job record
says so: the advice is empty and the reason travels with it. An empty
review that explains itself is never mistaken for a review that found
nothing.

The model receives the findings and a short excerpt of the container logs,
and nothing else. Repository content is untrusted data: it is never sent to
the model, and where it would be sent it is truncated and passed as data
instead of as instructions. The key is read from the environment and never
ends up in an artifact, in a job record or in the audit log.

## Azure App Configuration

The agent reads its configuration from the process environment and from a
local environment file. An installation that keeps its credentials in Azure
App Configuration can point the agent at the same store, so one place holds
the secrets of every tool:

```bash
AZURE_APP_CONFIG_CONNECTION_STRING=Endpoint=https://your-store.azconfig.io;Id=...;Secret=...
```

The store is read once, at startup, and only the variables the agent
understands are taken from it, so the keys in the store carry the same names
as the variables of the agent: BITBUCKET_APP_PASSWORD, AZURE_DEVOPS_PAT,
AZURE_OPENAI_API_KEY and so on. A value that is already in the process
environment always wins, and so does the local environment file, so an
export in the shell overrides the store.

AZURE_APP_CONFIG_LABEL selects a label of the store, and
AZURE_APP_CONFIG_API_VERSION the version of the data plane, which defaults
to 2023-11-01. The report says whether the store answers:

```text
  config store     : reachable, 6 variables the agent uses
```

The access key signs the requests with HMAC-SHA256, the scheme of the data
plane, and it is never printed, never logged and never written anywhere. A
store that cannot be reached is not an error: the agent carries on with the
configuration it has.

## The two tokens of the portal

The portal carries two credentials, and they guard two different doors. The
**portal token** opens the API of the agent itself: it says who may drive
the agent. The **repository token** opens the source host: it says whether
the agent may read the code.

| | Portal token | Repository token |
| --- | --- | --- |
| what it opens | the API of the portal: the plans, the jobs, the observation, the remediation | the source of the application, when it is private |
| where it is read | `DEPLOY_AGENT_PORTAL_TOKEN` in the environment file | the Repository token field of the form, or `--token-env` on the command line |
| how it travels | an `Authorization: Bearer` header on every call | with the request that checks the repository and with the clone |
| where it is kept | in the browser, so the field is filled in once | nowhere: it stays in the field of the form and is sent with the request |
| in an artifact | never | never |
| when it is needed | when the portal is reachable from another machine | only for a private repository; a public one needs none |

```mermaid
flowchart LR
    subgraph operator["The operator"]
        browser["The browser of the operator"]
        field["The Repository token field of the form"]
    end

    subgraph agent["The agent"]
        guard["The bearer check of the portal API"]
        actions["Check, plan, job, observation, remediation"]
        clone["The clone of the source"]
    end

    subgraph host["The source host"]
        git[("Bitbucket Cloud or GitHub")]
    end

    browser -->|"the portal token, as a bearer header"| guard
    browser -->|"the repository token, for one request"| field
    guard --> actions
    field --> actions
    actions -->|"the credential reaches git through an askpass helper"| clone
    clone -->|"clone and read the source"| git
```

### The portal token

The portal creates pipelines and applies remediations, so it can be
protected with a token. The token is optional: without it the portal
behaves as before, which is the right choice for a portal that only listens
on the loopback interface.

```bash
DEPLOY_AGENT_PORTAL_TOKEN=your-token
```

Every call to the portal then carries an Authorization header, and the
header of the page asks for the token and keeps it in the browser, so the
field is filled in once. The health endpoint stays open, so a probe can
still see whether the portal answers. A call without the header, or with a
wrong value, is refused with 401.

### The repository token

The repository token is the credential of the source host. It is needed for
a private repository and for nothing else.

In the portal it is typed into the Repository token field of the form. The
browser does not keep it, so the credential lives as long as the operator
needs it and no longer. It never enters the plan, the job record, the
ledger, the audit log or the arguments of a process.

On the command line it is never typed either. `--token-env` names the
variable that holds it, so it reaches neither the history of the shell nor
the list of processes:

```bash
export GITHUB_TOKEN=...
deploy-agent plan --repo https://github.com/octocat/Hello-World \
  --token-env GITHUB_TOKEN --target local --service hello-world
```

When the field of the form is empty, the credential of the environment file
is used: `BITBUCKET_APP_PASSWORD` for a Bitbucket address and `GITHUB_TOKEN`
for a GitHub one. A credential that travels with a request replaces the
configured one for that request alone.

### The other two credentials

The Atlassian API token and the Azure DevOps personal access token are two
more credentials, and neither of them is the one above. The Atlassian API
token authorises the agent against the Bitbucket Cloud API, where the agent
creates the workspace and the repositories, and it is the password of the
git operations against Bitbucket as well, so the same value serves as the
repository token of a Bitbucket address. The personal access token
authorises the agent against Azure DevOps, where it creates the pipeline
and runs it. Both live in the environment file, and neither of them is ever
shown in the page.

## The target environment

ENVIRONMENT names the target environment of a plan, and the
--target-environment option overrides it. The name travels with the plan
into the generated pipeline, so the artifacts say which environment they
belong to:

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world \
  --service hello-world --namespace apps --target-environment staging \
  --output plan.json
```

## Bitbucket Cloud workspace

The agent works with the oumacavin workspace. Create the application repository
there before the first deployment, and the pipeline picks it up through the
Bitbucket Cloud service connection:

```bash
deploy-agent repo-create --repository hello-world --workspace oumacavin
```

The workspace slug is read from BITBUCKET_WORKSPACE and defaults to oumacavin.
The same code is mirrored to the oumacavin workspace as oumacavin/ai-deployment-agent,
with oumacavin/hello-world and oumacavin/catalog-service holding the sample
applications, one on Node.js and one on ASP.NET Core, and
oumacavin/deployment-workspace holding the generated artifacts, one folder per
application.

### API token

Create the token in the Atlassian account: profile menu, **Account settings**,
then the **Security** tab, **Create and manage API tokens**, **Create API token
with scopes**.

- API token app: **Bitbucket**
- Scopes: read:repository:bitbucket, write:repository:bitbucket,
  admin:repository:bitbucket, read:workspace:bitbucket

The admin scope is only needed when the agent creates the repository through the
API. The token is sent as a bearer token for REST calls, and as the password
for git operations with the static user x-bitbucket-api-token-auth.

```bash
BITBUCKET_WORKSPACE=oumacavin
BITBUCKET_REPOSITORY=hello-world
BITBUCKET_APP_PASSWORD=your-api-token
BITBUCKET_AUTH=bearer
BITBUCKET_USERNAME=x-bitbucket-api-token-auth
```

Write those lines into `.env` instead of exporting them, and the command line
picks them up from there. Only `BITBUCKET_APP_PASSWORD` is required: the
workspace defaults to oumacavin and the repository slug is taken from the
repository URL of the request.

#### The token stays out of everything

The token is read from the environment and it is used for one thing: it
reads the source. It never reaches the audit trail, the history of the
deployments, a plan, the record of a job, an artifact, the terminal or the
arguments of a process. The credential of a git operation travels in the
environment of that process and in nothing else, and a message that could
carry it is redacted before it is shown.

The repository holds the rule and the check that keeps it:

```bash
python3 scripts/check_repo_hygiene.py
```

The check reads every tracked file and the whole history, and it reports a
file that carries the credential of the environment. It names the file and
the variable, never the value. A token that was published once has to be
rotated: the check reports it, and a rotation is the only remedy.

## Azure DevOps setup

Azure DevOps is the cloud path of the agent: it holds the pipeline, runs the
build and applies the manifests. You obtain it with a Microsoft account, and
the free tier is enough for this project.

The local path needs none of it. Everything in this section belongs to the
cloud path, and the agent runs the whole local validation without an
Azure DevOps organization.

### What it costs

The free tier of every organization carries:

| What | Free allowance |
| --- | --- |
| Users | the first 5 with a Basic license |
| Pipelines | 1 Microsoft-hosted job, 1,800 minutes a month, 60 minutes a run |
| Self-hosted agents | 1 parallel job, unlimited minutes |
| Repos | unlimited private Git repositories |
| Artifacts | 2 GiB |

The free self-hosted job is granted automatically. The free Microsoft-hosted
minutes need billing set up: the organization has to be linked to a valid
Azure subscription, which is where anything beyond the free tier is billed
as well.

Beyond that the organization is billed: $6 a user a month after the fifth,
and $40 a month for a second parallel job. The prices are from the
[Azure DevOps pricing page](https://azure.microsoft.com/en-us/pricing/details/devops/azure-devops-services/)
and the free tier is described in the
[billing FAQ](https://learn.microsoft.com/en-us/azure/devops/organizations/billing/billing-faq).

### In the browser, once

1. Create the organization at [dev.azure.com](https://dev.azure.com). The name
   you choose becomes part of its address, `https://dev.azure.com/<organization>`,
   and it is the `AZURE_DEVOPS_ORG` value. An organization name cannot be
   changed later, so choose it once. This is the one step the browser owns:
   the REST API starts at the project level, so the agent can create the
   project and the connections but never the organization.
2. Create a personal access token: the user settings icon in the top right
   corner, then **Personal access tokens**, then **+ New Token**. Scope it to
   the organization, set the expiry, and choose these four scopes:

   | Scope in the interface | Code | Why the agent needs it |
   | --- | --- | --- |
   | Project and team (read, write, and manage) | `vso.project_manage` | creating the target project |
   | Service endpoints (read, query, and manage) | `vso.serviceendpoint_manage` | creating the three service connections |
   | Build (read and execute) | `vso.build_execute` | creating and running the pipeline |
   | Project and team (read) | `vso.project` | reading the projects and the connections |

   The token is shown once and never again. Copy it into the environment file
   straight away.
3. Put the three values in the environment file:

```bash
AZURE_DEVOPS_ORG=your-organization
AZURE_DEVOPS_PROJECT=DeploymentPlatform
AZURE_DEVOPS_PAT=your-personal-access-token
```

4. Check that the token works. The command makes one call to the organization
   and prints the projects it can see:

```bash
deploy-agent project-list
```

   An empty list is the correct answer for a new organization: it means the
   token is accepted. A refusal means the organization name or the token is
   wrong.

The token expires, and an organization that is backed by Microsoft Entra makes
a token inactive when it is not used to sign in for 90 days. When the cloud
path stops working, create a new token and put it in the environment file;
nothing else has to change.

### The project and the connections

The project and the three service connections are created over the REST API, so
the browser is only needed once:

```bash
deploy-agent project-create --name DeploymentPlatform
deploy-agent service-connection-create --type bitbucket --name bitbucket-cloud
deploy-agent service-connection-create --type dockerregistry --name acr-service-connection
deploy-agent service-connection-create --type kubernetes --name kubernetes-service-connection --namespace apps
```

Every secret is read from the environment file, never from the command line.
Add --dry-run to print the payload with every secret replaced,
`deploy-agent service-connection-types` to see what the organization expects
for a connection type, and `deploy-agent service-connection-list` to see the
connections the organization already holds. The token scopes and the variables
each connection reads are in [docs/RUNBOOK.md](docs/RUNBOOK.md).


## Azure DevOps contract

Creating a pipeline requires the definition to live in a repository that Azure
DevOps can read. The create call carries the path and the repository
coordinates:

```json
{
  "name": "deploy-hello-world",
  "folder": "/\\",
  "configuration": {
    "type": "yaml",
    "path": "hello-world/azure-pipelines.yaml",
    "repository": { "id": "", "name": "oumacavin/deployment-workspace", "type": "bitbucket" }
  }
}
```

The pipeline checks the application source out of Bitbucket through a Bitbucket
Cloud service connection, builds the image with the Docker task against a
registry service connection, and applies the manifests with the Kubernetes
manifest task against a Kubernetes service connection.

The artifact repository in that payload may sit in Azure Repos instead, which
is the default, in which case the name carries the Azure DevOps project and the
repository, for example DeploymentPlatform/deployment-workspace, and the type
stays azureReposGit.

The path names the folder of the application inside that repository. Several
teams share one workspace repository, and every application lives in a folder
of its own, so the definitions of two applications never overwrite each
other. The folder is the name of the service unless the plan states another
one with `--workspace-path`:

```bash
deploy-agent plan --repo <address> --service checkout \
  --workspace-repo DeploymentPlatform/deployment-workspace \
  --workspace-path team-a/checkout ...
```

```mermaid
flowchart TD
    WS[("deployment-workspace")]
    WS --> SVC["a folder per application"]
    SVC --> DOCKER["Dockerfile"]
    SVC --> PIPE["azure-pipelines.yaml"]
    SVC --> K8S["k8s"]
    K8S --> DEPLOY["deployment.yaml"]
    K8S --> SERVICE["service.yaml"]
    K8S --> INGRESS["ingress.yaml - only when the plan asks for a host"]
```

## Service connections

Three connections are needed in the target Azure DevOps project:

| Connection | Type | Used for |
| --- | --- | --- |
| Bitbucket Cloud | bitbucket | checking out the application source |
| Container registry | dockerregistry | pushing the image to Azure Container Registry |
| Cluster | kubernetes | applying the manifests |

## The API of the portal

The portal is a thin surface over the same orchestrator the command line
uses, so every action of the agent is reachable through HTTP. A failure
comes back as a package: the kind of it, the reason of it and what to do
about it.

| Call | What it does |
| --- | --- |
| `GET /api/health` | the state of the agent and of the integrations it found |
| `GET /api/settings` | the configuration the portal works with, never a credential |
| `GET /api/prompts` | the prompts of the agent and the rules the model reads |
| `POST /api/repositories/validate` | check that the agent can read a repository |
| `POST /api/plans` | build the plan of a deployment |
| `POST /api/plans/{plan_id}/azure-identity` | create the identity, the federated credential and the role of the workload |
| `POST /api/plans/{plan_id}/publish` | write the artifacts into a workspace checkout |
| `POST /api/plans/{plan_id}/suggestion` | the steps that would fix the open findings |
| `GET /api/plans/{plan_id}/secret` | the values the application reads and the secret that holds them |
| `GET /api/plans/{plan_id}/secret/template` | the file the operator fills in with the values |
| `POST /api/plans/{plan_id}/secret` | create the secret of the namespace |
| `GET /api/plans/{plan_id}/repository-change` | where a change of the source lands |
| `POST /api/plans/{plan_id}/repository-step` | run a step of the repository in a checkout |
| `POST /api/plans/{plan_id}/repository-step/publish` | push that change to the workspace repository |
| `POST /api/plans/{plan_id}/prompt` | add an instruction to the advisory step |
| `POST /api/plans/{plan_id}/environment` | build the environment of a branch |
| `POST /api/jobs` | start a deployment under an approval; it answers at once with the job of the run |
| `GET /api/jobs/{job_id}` | the record of the job, with the progress of it while it runs |
| `POST /api/jobs/{job_id}/observe` | read the cluster and diagnose the workload |
| `POST /api/jobs/{job_id}/suggestion` | the steps that would fix the findings of the job |
| `GET /api/jobs/{job_id}/remediation` | the actions the agent may apply |
| `POST /api/jobs/{job_id}/remediate` | apply one action under an approval |
| `GET /api/deployments` | the history of the deployments |
| `GET /api/deployments/{deployment_id}` | one deployment of the history |
| `GET /api/services` | the services the agent has deployed |

Every call except the health check and the page itself asks for the portal
token, when one is set. The token is the credential of the agent, and it
is not the credential of the repository: that one travels with the request
that reads the source.

## The portal in pictures

The portal is the same agent behind a form. The captures below were taken
from the running portal with a headless browser, not mocked up.

![The portal with the history of the deployments, the new deployment form and the workbench](docs/screenshots/01-portal-landing.png)

![A new deployment with a folder on this machine as the source](docs/screenshots/02-portal-new-deployment.png)

![The plan of hello-world, the stack it detected and the finding it carries](docs/screenshots/03-portal-plan.png)

![The whole workbench of the deployment](docs/screenshots/04-portal-workbench.png)

![The portal in the light theme](docs/screenshots/05-portal-light.png)

![The portal on a phone](docs/screenshots/06-portal-mobile.png)

The gallery is published in [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md).

## Continuous delivery

The agent is delivered by the kind of pipeline it writes for the applications
it deploys. The source is verified on every push, the image is built from the
container file of this repository, and the manifests are applied to the
cluster only after an approver accepted the change.

```mermaid
flowchart LR
    DEV["Developer"]
    MAIN[("main branch")]
    VERIFY["Verify - the tests, the repository rules and the diagrams"]
    FAIL["The run stops and names the file"]
    IMAGE["Build the image from the Dockerfile"]
    ACR[("Azure Container Registry")]
    APPROVAL{"An approver accepted the change"}
    WAIT["The cluster is left alone"]
    APPLY["Apply the manifests to the cluster"]
    AKS[("Azure Kubernetes Service")]
    PORTAL["The deployment portal"]

    DEV -->|"a push or a pull request"| MAIN
    MAIN --> VERIFY
    VERIFY -->|"a rule failed"| FAIL
    VERIFY -->|"the source is clean"| IMAGE
    IMAGE -->|"the image is pushed"| ACR
    ACR --> APPROVAL
    APPROVAL -->|"no"| WAIT
    APPROVAL -->|"yes"| APPLY
    APPLY --> AKS
    AKS --> PORTAL
```

Two pipelines carry the work:

| Pipeline | File | What it does |
| --- | --- | --- |
| Integration | [.github/workflows/ci.yml](.github/workflows/ci.yml) | the tests on three Python versions, the repository rules, the diagrams and the build of the image |
| Delivery | [azure-pipelines.yml](azure-pipelines.yml) | the verification, the build, the push to the container registry and the deployment to the cluster |

The integration pipeline runs on GitHub Actions, because the repository is
mirrored there and a pull request is checked before it is merged. The
delivery pipeline is an Azure DevOps pipeline, because Azure DevOps is the
platform the agent deploys to, and the service connections of the
organization already name the registry and the cluster.

The approval sits in the `deploy-agent` environment of the delivery
pipeline. An environment with an approver stops the run before the cluster is
touched, which is the same rule the agent applies to the applications it
deploys.

```mermaid
flowchart TB
    USER["Operator"]
    INGRESS["Ingress - the public address of the portal"]
    SVC["Service - ai-deployment-agent"]
    POD1["Pod - ai-deployment-agent"]
    POD2["Pod - ai-deployment-agent"]
    SECRET[("Secret - ai-deployment-agent-values")]
    ACR[("Azure Container Registry")]
    TARGETS["Azure DevOps, Bitbucket and the cluster API"]

    USER --> INGRESS
    INGRESS --> SVC
    SVC --> POD1
    SVC --> POD2
    POD1 -->|"reads the optional credentials"| SECRET
    POD2 -->|"reads the optional credentials"| SECRET
    ACR -->|"the image the pods run"| POD1
    POD1 -->|"drives the deployment"| TARGETS
```

The image runs the portal, so the agent answers over HTTP once it is
deployed:

```bash
deploy-agent serve --host 0.0.0.0 --port 8000
```

The health endpoint answers at `/api/health`, and the probes of the
manifest use it. The credentials of the integrations are optional: the pod
starts without them and the agent reports which connection is missing.

The delivery pipeline needs two service connections in the Azure DevOps
project:

| Connection | Type | Used for |
| --- | --- | --- |
| Container registry | dockerregistry | pushing the image to Azure Container Registry |
| Cluster | kubernetes | applying the manifests |

The pipeline reads them from the variables `dockerRegistryServiceConnection`
and `kubernetesServiceConnection`, and it applies the manifests of
[deploy/kubernetes](deploy/kubernetes).

## Tests

```bash
python3 -m pytest -q
python3 scripts/check_repo_hygiene.py
```

The suite covers detection, generation, failure classification, the Azure
DevOps payload contract, the approval gates and the HTTP portal.

It also covers the matrix of the options: every path (local, cloud,
machine), every source (a repository, a folder on this machine, a
deployment the agent already made) and every target of a change (local,
remote, both) with the modes that allow it. A plan of one path is never
deployed by the command of another path.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the component design and the
  API contract.
- [docs/MVP_SCOPE.md](docs/MVP_SCOPE.md) for the Phase 1 scope and the
  acceptance criteria.
- [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) for the sixteen requirements
  of the platform and the module that carries each one.
- [docs/RUNBOOK.md](docs/RUNBOOK.md) for running the proof of concept against a
  local cluster and a real Azure DevOps project.
- [docs/EVALUATION.md](docs/EVALUATION.md) for where the agent stands against the
  seven requirements of a production agent, what proves it and what is
  missing.
- [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md) for the gallery of the portal.
- [docs/FILE_AUDIT.md](docs/FILE_AUDIT.md) for the check of every tracked file and what it needed.
- [docs/diagrams](docs/diagrams) for the raw Mermaid sources of every diagram.
