# AI Deployment Agent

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

```text
src/deploy_agent/
  config.py            settings loaded from the environment
  envfile.py           loader for the local environment file
  errors.py            configuration errors that carry an operator-facing remedy
  models.py            domain models for requests, plans, jobs and findings
  detection.py         deterministic stack detection with recorded evidence
  generators/          Dockerfile, pipeline and manifest generation
  integrations/        Azure DevOps, Bitbucket, Kubernetes and model adapters
  diagnosis.py         failure classification and remediation proposals
  orchestrator.py      state machine, approval gates and audit trail
  api.py               HTTP portal
  cli.py               command line interface
  portal/              browser interface
```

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
    k8s["Kubernetes cluster"]
    url["Public URL"]

    dev -->|"repository, branch, target, approver"| portal
    portal --> agent
    agent -->|"reads source"| bb
    agent -->|"creates pipeline, queues run, polls build"| ado
    ado -->|"builds and pushes image"| acr
    ado -->|"applies manifests"| k8s
    k8s --> url
    agent -->|"observes pods, events and logs"| k8s
    agent -->|"live URL, findings and proposed fix"| dev
```

Key diagrams:

- [System context](docs/diagrams/system-context.mmd)
- [Workspace topology](docs/diagrams/workspace-topology.mmd)
- [Bitbucket integration](docs/diagrams/bitbucket-integration.mmd)
- [Service connection matrix](docs/diagrams/service-connection-matrix.mmd)
- [Credential flow](docs/diagrams/credential-flow.mmd)
- [Container architecture](docs/diagrams/container-architecture.mmd)
- [Deployment sequence](docs/diagrams/deployment-sequence.mmd)
- [Job state machine](docs/diagrams/job-state-machine.mmd)
- [Security trust boundaries](docs/diagrams/security-trust-boundaries.mmd)
- [Failure taxonomy](docs/diagrams/failure-taxonomy.mmd)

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

Plan a deployment without touching any cloud system:

```bash
deploy-agent plan \
  --repo https://bitbucket.org/oumacavin/hello-world \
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
```

Validate the whole loop locally, without a cloud account. The agent builds
the image, loads it into a kind cluster and applies the generated manifests:

```bash
kind create cluster --name kind-deploy-agent
deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent
```

The same machine can also host a registry, which is what the Azure DevOps
path pushes to. The script creates it and the cluster that can pull from it:

```bash
./scripts/setup_local_registry.sh
deploy-agent plan --repo <bitbucket-url> --service hello-world \
  --registry localhost:5000 --registry-endpoint local-registry --output plan.json
```

Publish the generated artifacts into a workspace repository checkout, then
execute the pipeline under an approval:

```bash
deploy-agent publish --plan plan.json --destination ../deployment-workspace
deploy-agent execute --plan plan.json --approver cavin.otieno --output job.json
```

Start the portal:

```bash
deploy-agent serve --host 127.0.0.1 --port 8000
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
with oumacavin/hello-world holding the sample application and
oumacavin/deployment-workspace holding the generated artifacts.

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

## Azure DevOps setup

The project and the three service connections are created over the REST API, so
the browser is only needed once, to create the organization and the personal
access token:

```bash
deploy-agent project-create --name DeploymentPlatform
deploy-agent service-connection-create --type bitbucket --name bitbucket-cloud
deploy-agent service-connection-create --type dockerregistry --name acr-service-connection
deploy-agent service-connection-create --type kubernetes --name kubernetes-service-connection --namespace apps
```

Every secret is read from the environment file, never from the command line.
Add --dry-run to print the payload with every secret replaced, and
`deploy-agent service-connection-types` to see what the organization expects
for a connection type. The token scopes and the variables each connection
reads are in [docs/RUNBOOK.md](docs/RUNBOOK.md).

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
    "path": "azure-pipelines.yaml",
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

## Service connections

Three connections are needed in the target Azure DevOps project:

| Connection | Type | Used for |
| --- | --- | --- |
| Bitbucket Cloud | bitbucket | checking out the application source |
| Container registry | dockerregistry | pushing the image to Azure Container Registry |
| Cluster | kubernetes | applying the manifests |

## Tests

```bash
python3 -m pytest -q
python3 scripts/check_repo_hygiene.py
```

The suite covers detection, generation, failure classification, the Azure
DevOps payload contract, the approval gates and the HTTP portal.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the component design and the
  API contract.
- [docs/MVP_SCOPE.md](docs/MVP_SCOPE.md) for the Phase 1 scope and the
  acceptance criteria.
- [docs/RUNBOOK.md](docs/RUNBOOK.md) for running the proof of concept against a
  local cluster and a real Azure DevOps project.
- [docs/diagrams](docs/diagrams) for the raw Mermaid sources of every diagram.
