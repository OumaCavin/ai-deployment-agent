# Runbook

## The deployment paths

The agent deploys in three ways. The local path runs on this machine: it
builds the image, pushes it to a registry on the same machine and applies
the manifests to a kind cluster. The cloud path creates a pipeline in Azure
DevOps that deploys to a cluster of the cloud. The machine path runs the
container on a virtual machine the agent reaches over SSH.

Each path carries its own configuration and never reads the configuration
of the other one:

| Purpose | Variable |
| --- | --- |
| the kind cluster of this machine | `DEPLOY_AGENT_LOCAL_CLUSTER` |
| the context of the local cluster | `DEPLOY_AGENT_LOCAL_CONTEXT` |
| the kubeconfig of the local cluster | `DEPLOY_AGENT_LOCAL_KUBECONFIG` |
| the namespace of the local deployment | `DEPLOY_AGENT_LOCAL_NAMESPACE` |
| the registry of the local deployment | `DEPLOY_AGENT_LOCAL_REGISTRY` |
| the port of the port forward | `DEPLOY_AGENT_LOCAL_PORT` |
| the local API of ngrok | `DEPLOY_AGENT_NGROK_API_PORT` |
| the organization of the cloud path | `AZURE_DEVOPS_ORG` |
| the project of the cloud path | `AZURE_DEVOPS_PROJECT` |
| the token of the cloud path | `AZURE_DEVOPS_PAT` |
| the connections of the pipeline | `DEPLOY_AGENT_CLOUD_*_CONNECTION` |
| the cluster of the cloud path | `DEPLOY_AGENT_CLOUD_KUBECONFIG`, `DEPLOY_AGENT_CLOUD_CONTEXT` |
| the namespace of the cloud deployment | `DEPLOY_AGENT_CLOUD_NAMESPACE` |
| the machine of the machine path | `DEPLOY_AGENT_VM_HOST`, `DEPLOY_AGENT_VM_USER` |
| the key of the machine path | `DEPLOY_AGENT_VM_IDENTITY_FILE` |
| the registry the machine pulls from | `DEPLOY_AGENT_VM_REGISTRY` |
| the directory of the machine path | `DEPLOY_AGENT_VM_DIRECTORY` |

KUBECONFIG, KUBECONFIG_CONTEXT and KUBERNETES_NAMESPACE are the older names
of the three local values and still work. The kubeconfig of the local path
is never used for the Kubernetes service connection of the cloud path, so a
kind cluster cannot end up in the pipeline that deploys to the cloud.

The plan says which path it belongs to, and every command refuses a plan
of the other path:

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world \
  --target local --service hello-world --namespace apps \
  --registry localhost:5000 --output plan.json

deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent --output job.json
```

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world \
  --target cloud --service hello-world --namespace apps \
  --source-endpoint bitbucket-cloud --registry-endpoint acr-service-connection \
  --cluster-endpoint kubernetes-service-connection --output plan.json

deploy-agent execute --plan plan.json --approver cavin.otieno --output job.json
```

The report says what each path is ready for:

```bash
deploy-agent doctor
```

```text
  local path       : cluster kind-deploy-agent, namespace apps, registry localhost:5000, port 8080
    ready to deploy locally: yes
  cloud path       : organization my-org, project my-project, token present, connections bitbucket-cloud / acr-service-connection / kubernetes-service-connection, namespace production, context aks-production
    ready to deploy to the cloud: yes
  machine path     : host 203.0.113.10, user deploy, port 22, runtime docker, registry registry.example.com, directory /opt/deploy-agent
    ready to deploy to the machine: yes
```

## Local cluster

A local cluster is the fastest way to validate the deployment half of the
loop. No cloud account is needed: the agent builds the image on the machine
and applies the same manifests the Azure DevOps pipeline would consume.

### After a reboot

A restart takes the registry container and the cluster with it. Bring them
back in this order:

```bash
# 1. Docker first: the script and the cluster need a running engine
docker ps

# 2. the cluster and the registry, from the folder of the agent
cd ~/projects/BCS/ai-deployment-agent
./scripts/setup_local_registry.sh

# 3. the agent itself
source .venv/bin/activate
deploy-agent doctor
```

The script is safe to run again. A cluster that still pulls from the
registry is kept, a cluster that is missing is created, and the registry
container is started again. If the cluster is there but its nodes did not
come back, the script asks whether to recreate it: the workloads on it are
gone after a restart anyway.

The report of the doctor says what is ready: the cluster and its context,
the registry, the namespace, the advisory model and the dry-run switch.

Then deploy, from the browser or from the command line. The portal runs on
the machine that holds the cluster, so the browser deploys against it:

```bash
deploy-agent serve --host 127.0.0.1 --port 8000
```

The same deployment from the command line:

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/catalog-service \
  --target local --service catalog-service --namespace apps \
  --image-repository catalog-service --registry localhost:5000 \
  --registry-endpoint local-registry --output plan.json

deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent --output job.json
```

The port forward has to be running while the workload is verified, because
the last check asks the application whether it answers:

```bash
kubectl --context kind-kind-deploy-agent port-forward service/catalog-service -n apps 8080:80
```

```bash
deploy-agent observe --job job.json --plan plan.json --output job.json
deploy-agent verify --plan plan.json --destination ../deployment-workspace --url http://localhost:8080/
```

Two switches decide what the agent is allowed to do. `DEPLOY_AGENT_DRY_RUN=false`
lets it act, and the approver name says who accepted the change: the portal
refuses a deployment without one, and the command line refuses a remediation
without one.

### Without a registry

The agent loads the image into the cluster nodes, so the cluster never pulls
anything.

```bash
kind create cluster --name kind-deploy-agent
kubectl config use-context kind-kind-deploy-agent
```

kind names the context after the cluster, so the cluster kind-deploy-agent
gives the context kind-kind-deploy-agent. The --cluster flag of the
deployment takes the name of the cluster and kubectl takes the name of the
context.

Then plan and deploy:

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world \
  --target local \
  --service hello-world --namespace apps --image-repository helloworld \
  --host app.example.com --output plan.json

deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent
```

The command clones the source, builds the generated container file, loads the
image into the cluster, applies the manifests and waits for the rollout. Add
--dry-run to see the exact commands without running them.

The deployment uses the context that kubectl has selected, which is the one
kind sets, and only uses a configured context when the kubeconfig really
holds it. Pass --context to point the deployment at another cluster. The
command checks that the cluster answers before it builds the image, so an
unreachable cluster is reported in seconds rather than after a long build.

### With the local registry

The same machine can host a registry, which is what the Azure DevOps path
needs: the pipeline pushes the image there and the cluster pulls it. The
script writes the kind configuration that mirrors the registry into the nodes
and creates the cluster, so it replaces the plain kind create above.

```bash
./scripts/setup_local_registry.sh
```

The registry answers on localhost:5000. Plan with that host so the image
reference in the manifests matches the image that was pushed:

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world \
  --target local \
  --service hello-world --namespace apps --image-repository helloworld \
  --registry localhost:5000 --registry-endpoint local-registry \
  --output plan.json

deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent
```

The script is safe to run more than once. A cluster that already carries the
registry mirror is kept. A cluster that was created without it cannot pull
from the registry, so the script says so and offers to recreate it, which
removes the workloads on that cluster.

### Observing the workload

The local deployment writes a job record with the same shape the Azure DevOps
path writes, so the observation loop runs against the local cluster too:

```bash
deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent --output job.json
deploy-agent observe --job job.json --plan plan.json --output job.json
```

The observation reads the pod states, the events and the logs, classifies what
it finds and proposes the allowlisted actions. It prints the command that
applies each action, identifier and all, so the command can be copied as it
is. A remediation runs only with an explicit approver:

```bash
deploy-agent remediate --job job.json --plan plan.json \
  --action increase_memory_limit --approver cavin.otieno
```

The kind of the action is enough to select it. The full identifier, for
example out_of_memory-c98f39b202-increase_memory_limit, selects the same
action, and an unknown identifier prints the available actions instead of a
traceback.

To watch the loop work, break the deployment first. Give the workload a
memory limit it cannot live with:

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

The container is killed for exceeding its memory limit. The observation reports
the out of memory finding, and the action it proposes raises the limit again:

```bash
deploy-agent remediate --job job.json --plan broken.json \
  --action increase_memory_limit --approver cavin.otieno
```

The rollout of the broken deployment never completes, so the deployment is
reported as failed and the job is still written. That is the point: the
observation loop exists to explain a deployment that did not become healthy.
The rollout wait is 180 seconds by default, and --rollout-timeout 60 makes
the loop quicker.

Breaking the image reference does not work here. The agent pushes exactly the
image the manifest names, so the cluster still finds it.

### Reading the endpoint

A kind cluster has no ingress controller, so the endpoint is read through a
port forward:

```bash
kubectl --context kind-kind-deploy-agent port-forward service/hello-world -n apps 8080:80
```

Then open http://localhost:8080.

## Portal

```bash
cp .env.example .env
deploy-agent serve --host 127.0.0.1 --port 8000
```

The portal reads `.env` on start up. Sourcing the file is still possible, and
an exported value always wins over the file.

Open **http://127.0.0.1:8000** in a browser. The health endpoint answers at
`/api/health`.

A deployment runs in the background, so the browser does not wait for it. The
panel of the deployment shows the run while it happens: the state of it and
the time it takes, the phases of the run with the time each one took, and the
log of it with the time of every line. The result of the deployment takes the
place of the progress when the run is over. A run that fails keeps the reason
of it in the phase that failed and in the log, and the attempt stays in the
history.

The button in the header switches the colours of the page between the dark
theme and the light one. The choice is kept in the browser, so the page
opens in the colours it was left in.

The form carries the repository, the target cluster and the connection
parameters:

| Group | Field | What it is |
| --- | --- | --- |
| the repository | Repository URL | the address of the application repository |
| | Provider | leave it on "read from the address" |
| | Branch | leave it empty and the branch the repository publishes is used |
| | Repository token | only for a private repository, never stored in the plan |
| the target cluster | Kubeconfig | the path of the kubeconfig of the cluster |
| | Kubeconfig context | the context of that kubeconfig |
| | Cluster connection | the name of the Kubernetes service connection of the cloud path |
| the connection parameters | Bitbucket connection | the name of the service connection that reads the source |
| | Registry connection | the name of the service connection of the registry |
| | Registry | the host the target pulls the image from |
| | Image repository | the name of the image |
| | Namespace | the namespace of the deployment, the one of the path when it is empty |
| | Container port | leave it empty and the port is read from the code |
| | Public host | the host the live URL carries |
| | Workspace repository, Workspace folder | where the generated artifacts are published |

Press **Check repository** before generating a plan: it answers whether the
address may be read, which provider holds it and which branch it publishes,
without generating anything.

**Generate plan** returns the detected stack, the findings and the plan. A
field the form leaves empty falls back to the profile of the path, the same
way the command line falls back, so the plan of the portal and the plan of
the command line are the same plan. The two buttons under the plan need the
approver name, and the deployment is refused without one: the name is the
record of who accepted the change. The button follows the path of the plan: **Deploy to the
local cluster** builds the image, pushes it to the registry and applies the
manifests on the machine that runs the portal, and **Execute pipeline**
creates the pipeline of the cloud path and runs it. **Observe cluster** reads
the workload and lists the findings with the actions that would fix them, in
the **Findings** tab of the same panel, without touching the result of the
deployment.

The local path runs on the machine that holds the portal, so the browser
deploys against the kind cluster of that machine. The same deployment from
the command line:

```bash
deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent --output job.json
```

A plan of the machine path is refused with the command that deploys it,
because the portal does not reach a machine over SSH:

```text
the plan was built for the machine path, and the portal deploys the local
path and the cloud path. Deploy a plan of the machine path with
'deploy-agent vm-deploy --plan <the plan file>'.
```

### A failure in the portal

A failure is packaged, and the package is shown where the thing that failed
would have been. The kind of the failure, the reason of it and what to do
about it travel in the answer of the agent, and the portal shows all three:

```text
The repository could not be read                              [REPOSITORY]

the agent could not read the repository: github clone failed: warning:
Could not find remote branch main to clone.

WHAT TO DO

Check the address of the repository, the branch it publishes and the token
of the repository. A private repository needs a token with the read scope,
and the branch has to exist on the remote.

The detail
```

The raw output stays behind **The detail**, and it carries no credential: the
reason is redacted before it leaves the agent. A failure that the agent did
not expect is answered in words as well, and the whole trace is in the log
of the portal.

A plan that could not be built is reported under the form that asked for it,
because the deployment it would have opened does not exist yet.

### The colours of the decisions

The agent decides in a few ways, and every decision has a colour:

| Colour | What it means | Where it appears |
| --- | --- | --- |
| green | it worked | a deployment that is up, an address that answers, an action of low risk |
| amber | it is under way, or it needs attention | a run that is going, a finding of a warning, a step of medium confidence |
| red | it failed | a failed deployment, a finding of an error, a step that failed, a failure of the agent |
| blue | the agent proposes it | the path of a plan, an approved change, a step of high confidence |
| grey | the agent does not know it yet | the stack of a plan, a step of low confidence |

The state of a deployment, the severity of a finding, the confidence of a
step, the risk of an action and the kind of a failure each carry their own
colour, and a badge names them beside the text.

### The progress of a deployment

The steps of a deployment are read as a line of progress. The bar says how
many of the steps succeeded, and every step is one event with a dot of the
colour of its own outcome, so a reader sees where the deployment stopped
without opening the record of the job.

### The panels of the page

The page carries three panels: the history of the deployments, the form of
a new deployment, and the deployment of the page. The deployment appears
with its plan, and its tabs are the views of that one deployment. A tab
appears when the panel behind it has content, and a panel appears when the
thing it depends on exists, so the reader never meets an empty box.

The prompts of the agent are part of the settings, because they are a choice
of the deployment. Each field below says what it is, why the agent needs it,
and what a filled field looks like. The samples come from the catalogue
service on the local path.

#### New deployment

The choices of a new deployment. The **source** is the first one: a
repository the agent connects to, a folder on this machine, or a deployment
the agent already made, and the form carries the fields of that source
alone. Then the **Deployment path** decides which fields the rest of the
form carries: a machine holds no pipeline and no kubeconfig, and a kind
cluster needs no service connection. The fields of the other paths are
hidden when the path is made, and they are not sent, so a plan carries the
coordinates of its own path and none of the others.

| Field | What it is | Why the agent needs it | Sample |
| --- | --- | --- | --- |
| Repository URL | the address of the application repository | the agent clones it to read the stack, the start command, the health route and the manifest of the application; nothing else is known before that | `https://bitbucket.org/oumacavin/catalog-service` |
| Provider | read from the address, or stated | a Bitbucket address is read by the Bitbucket connector and a GitHub address by the GitHub connector; stating it skips the lookup | `bitbucket` |
| Branch | the branch the repository publishes | the plan describes that branch, so the image and the manifests match the code that is deployed | `main` |
| Repository token | only for a private repository | it reads the repository; it is used for the check and the clone, and it never enters the plan, the job record, the audit log or the arguments of a process | empty, because the credential of the environment file is used |
| Service name | the name of the workload and of the service | Kubernetes names the deployment, the service and the image repository after it, and the live URL carries it; empty takes the name of the repository | empty, which is `catalog-service` for this repository |
| Deployment path | local, cloud or machine | the path decides which configuration is read and which artifacts are produced; every command refuses a plan of another path | `local` |
| Namespace | the namespace of the deployment | the manifests are applied in it; empty means the namespace of the path | empty, which is `apps` on the local path |
| Container port | empty reads the port from the code | the probe, the service and the live URL need the port the application listens on | empty, which is `8080` for this service |
| Image repository | the name of the image | it is the name the registry holds and the cluster pulls; empty means the service name | `catalog-service` |
| Registry | the host the target pulls the image from | the manifest carries that host, so the cluster pulls exactly the image that was pushed; empty loads the image into the kind nodes instead | `localhost:5000` |
| Public host | the host the live URL carries | it becomes the host of the ingress; empty means the deployment publishes no public URL, because the local path publishes its own address through the tunnel instead | `app.example.com` on the cloud path, empty on the local path |
| Workspace repository | the repository that holds the generated artifacts | Azure DevOps reads the pipeline definition from it, so it has to be a repository the organization can read | `oumacavin/deployment-workspace` |
| Workspace folder | the name of the service | several teams share one workspace repository, so every application gets a folder of its own | `catalog-service` |
| Bitbucket connection | the name of the service connection that reads the source | only the cloud path: the pipeline checks the source out through it | `bitbucket-cloud` |
| Registry connection | the name of the service connection of the registry | only the cloud path: the Docker task logs in through it | `acr-service-connection` |
| Cluster connection | the name of the Kubernetes service connection | only the cloud path: the manifest task applies through it | `kubernetes-service-connection` |
| Kubeconfig | the path of the kubeconfig of the cluster | kubectl needs it to reach the cluster; it is a path in the form, never a credential | `/home/cavin/.kube/config` |
| Kubeconfig context | the context of that kubeconfig | a kubeconfig holds several clusters, and the context says which one is the target | `kind-kind-deploy-agent` |
| Instruction for the model | an instruction the advisory step of this deployment reads | it is an input of the plan, so the same repository and the same inputs generate the same advice; it changes no artifact and no cluster | `always name the health route in the review` |

**Check repository** answers whether the address may be read, which provider
holds it and which branch it publishes, without generating anything:

```text
bitbucket: oumacavin/catalog-service on main, readable
```

#### The prompts of the agent

The prompts sit in the panel of the settings, because they are a
choice of the deployment.

The prompts are reviewed code, and the panel shows them, so a developer sees
how the agent is told to answer before the agent answers. The model is
optional: without it the agent plans, deploys, observes and remediates just
the same.

| Prompt | What it is | What it receives | Sample |
| --- | --- | --- | --- |
| troubleshooting | explains a failure in plain language and names the change that would fix it | the findings of the observation and a short excerpt of the container logs; the repository content is never sent | "You are a Kubernetes troubleshooting assistant. Explain the failure in plain language for a developer." |
| connectivity | proves that the advisory endpoint answers | a fixed prompt and nothing else | "You are a connectivity probe for a deployment agent. You receive no repository content and no logs." |
| guidance | reviews a plan against the rules of the agent and names what would break it | the detected facts, the findings and the names of the artifacts, as data; the rules themselves are the system prompt | "You are the advisory reviewer of a zero-touch deployment agent." |

Neither prompt selects a remediation, writes a Dockerfile, a pipeline or a
manifest, or receives a credential. Repository content is untrusted data:
where it would be sent it is truncated and passed as data instead of as
instructions.

Under them the operator may add an instruction of their own to the
advisory step of that deployment. It is an input of the plan, so it
travels with the plan file and reaches the model wherever the model
speaks about that deployment: the review of the plan, the ranking of the
next step and the explanation of a failure.

```bash
deploy-agent prompt-add --plan plan.json --text "always name the health route in the review"
deploy-agent prompt-show --plan plan.json
```

The instruction is advice and nothing else: it changes no artifact, no
finding and no cluster, and it is never a command.

#### The rules the model reads

The guidance prompt carries the rules of the agent, and they live in the
package next to the code that applies them:

| Document | What it holds |
| --- | --- |
| `src/deploy_agent/knowledge/SKILL.md` | the procedure: how a repository becomes a container image, a pipeline and manifests, and what is checked |
| `src/deploy_agent/knowledge/stack-detection.md` | the facts to read per stack, the base images they imply, and the dependency check |
| `src/deploy_agent/knowledge/artifact-rules.md` | the contract of the container file, the pipeline, the manifests and the build context |
| `src/deploy_agent/knowledge/verification.md` | the checks, the reproduce comparison and how to prove a deployment |

The model reads all four, so what it says about a plan follows the same
contract the generators write to. Ask it about any plan at any time:

```bash
deploy-agent guidance --plan plan.json
```

```text
The plan follows the rules of the agent.

What would break:
- The build context carries the environment file of the repository.

What to check:
- Check that the health route answers before the rollout.
```

The answer is advisory. It changes no artifact, no finding and no cluster,
and it travels with the job so a reader sees what the model thought next to
what the agent did.

#### The three paths in the panel

The **Deployment path** field is the target of the deployment. It decides
which configuration the agent reads, which artifacts it generates and which
command carries the deployment out, and every command refuses a plan of
another path.

| Path | What the agent does | What you get | Where it runs |
| --- | --- | --- | --- |
| local | it clones the source itself, builds the image with Docker, pushes it to the registry, applies the manifests with kubectl and opens a tunnel to the workload | `http://localhost:8080` | on the machine of the operator |
| cloud | it writes the container file, the pipeline definition and the manifests, creates the pipeline in Azure DevOps and waits for the run and for the ingress to answer | `https://app.example.com` | in the pipeline, against the cluster of the cloud |
| machine | it builds the image, pushes it to a registry the machine can pull from, copies a compose file over SSH and starts the container | `http://203.0.113.10:3000` | on the machine |

The fields that matter change with the path, the form shows the fields of the
chosen path only, and every field the path does not read may be left empty.

The group of the **Values from Azure Key Vault** follows the path as well:
it belongs to the cloud path, because the Key Vault CSI driver of the
cluster syncs the values into the namespace, and the local and machine
paths carry no driver. A row of a reference that the operator added by
mistake can be taken away again with **Remove**, and a value the operator
added to the panel of the values can be taken away the same way.

Every field of the page carries a hint that shows when the reader hovers
it, so the field is learned without leaving the page. The hint says what
the field is and what the agent does with it.

**The local path, filled in**

| Field | Value |
| --- | --- |
| Repository URL | `https://github.com/OumaCavin/tour` |
| Provider | read from the address |
| Branch | empty, the branch the repository publishes is used |
| Repository token | empty, the repository is public |
| Service name | empty, the name of the repository is used: `tour` |
| Deployment path | local (kind cluster on this machine) |
| Namespace | empty, the namespace of the path is used: `apps` |
| Container port | empty, the port is read from the code: `3000` |
| Image repository | empty, the name of the workload is used: `tour` |
| Registry | `localhost:5000`, the registry the setup script starts; empty when `DEPLOY_AGENT_LOCAL_REGISTRY` holds it, and without a registry the image is loaded into the kind nodes instead |
| Public host | empty, the local path has no ingress; the tunnel carries the address |
| Workspace repository, workspace folder | empty, only the cloud path publishes the artifacts |
| The three service connections | empty, only the cloud path uses them |
| Kubeconfig, kubeconfig context | empty, kubectl selects the kind cluster by itself |
| Approver | `cavin` |

**The cloud path, filled in**

| Field | Value |
| --- | --- |
| Repository URL | `https://bitbucket.org/oumacavin/catalog-service` |
| Provider | read from the address |
| Branch | `main` |
| Repository token | empty, the credential of the environment file is used |
| Service name | empty, the name of the repository is used: `catalog-service` |
| Deployment path | cloud (Azure DevOps pipeline) |
| Namespace | empty, the namespace of the path is used: `default` |
| Container port | empty, the port is read from the code |
| Image repository | empty, the name of the workload is used |
| Registry | `myregistry.azurecr.io`, the registry the pipeline pushes to |
| Public host | `app.example.com`, the host of the ingress |
| Workspace repository | `oumacavin/deployment-workspace` |
| Workspace folder | `catalog-service`, the folder of the application in that repository |
| Bitbucket connection | `bitbucket-cloud` |
| Registry connection | `acr-service-connection` |
| Cluster connection | `kubernetes-service-connection` |
| Kubeconfig, kubeconfig context | empty, the pipeline reaches the cluster through the cluster connection |
| Approver | `cavin` |

The cloud path reads the pipeline definition from the workspace repository,
so the artifacts have to be there before the pipeline is created:

```bash
deploy-agent publish --plan plan.json --destination ../deployment-workspace
git -C ../deployment-workspace add . && git -C ../deployment-workspace commit -m "feat(pipeline): add generated deployment pipeline"
git -C ../deployment-workspace push
```

**The machine path, filled in**

The machine path is deployed from the command line, so the panel refuses it
and names the command that deploys it.

| Field | Value |
| --- | --- |
| Repository URL | `https://bitbucket.org/oumacavin/hello-world` |
| Provider | read from the address |
| Branch | empty |
| Repository token | empty, the credential of the environment file is used |
| Service name | empty, the name of the repository is used: `hello-world` |
| Deployment path | machine (virtual machine over SSH) |
| Namespace | empty, the namespace of the path is used: `default` |
| Container port | empty, the port is read from the code |
| Image repository | empty, the name of the workload is used |
| Registry | `registry.example.com`, the registry the machine pulls from |
| Public host | empty, the address of the machine comes from `DEPLOY_AGENT_VM_HOST` |
| Workspace repository, workspace folder | empty, the machine path creates no pipeline |
| The three service connections | empty, the machine path creates no pipeline |
| Kubeconfig, kubeconfig context | empty, the machine path reaches no cluster |
| Approver | `cavin` |

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world --target vm \
  --registry registry.example.com --output plan.json

deploy-agent vm-deploy --plan plan.json --approver cavin.otieno --output job.json
```

#### Plan

The plan is the reviewable record of what the agent intends to do. It names
the stack it found, the findings that still stand in the way, and the
evidence for every decision it took.

| Field | What it is | Why the agent needs it | Sample |
| --- | --- | --- | --- |
| id | the identity of the plan | it names the job, the audit entries and the image tag of the deployment | `59d5e4ecb169` |
| target | the path the plan belongs to | every command refuses a plan of another path, so a plan never deploys against the wrong cluster | `local` |
| language, framework | the stack that was detected | they decide the generator and the shape of the artifacts | `dotnet`, `dotnet` |
| runtime_version | the version the project asks for | the base image carries it, so the image exists for that version | `net9.0` |
| package_manager | npm, pip, nuget, maven or go | the install step of the container file uses it | `nuget` |
| port | the port the application listens on | the probe, the service and the live URL need it | `8080` |
| port_source | where the port was read from: the start command, the source or the default of the framework | the port of the start command is the port that serves, so it wins | `the start command` |
| runtime_needs_dev_dependencies | the start command runs a tool of the project that is a development dependency | the image keeps the development dependencies, or the container starts without the tool | `true` |
| build_command | the command that produces the application | it is the build stage of the container file | `dotnet publish -c Release -o /app` |
| start_command | the command that starts the application | it is the entry point of the image, and it only names a file the repository carries | `dotnet CatalogService.dll` |
| base_image | the image the build starts from | it is an image that exists for the detected version | `mcr.microsoft.com/dotnet/sdk:9.0` |
| evidence | the files that justified the detection | a reviewer can audit the plan without reading the code | `["catalogservice.csproj", "health route /health"]` |
| confidence | how sure the detector is | a low confidence becomes a finding that asks for a confirmation | `high` |
| install_command | the install step | it is the layer that installs the dependencies | empty, because nuget restores inside the build command |
| build_stage_command | the build step | it runs before the runtime stage | `dotnet publish -c Release -o /app` |
| manifest_files | the manifests the repository carries | a repository that ships Helm or Kustomize tells the agent not to invent its own | `[]`, the repository ships none |
| runtime_note | the deviation the detector found | it is reported as a finding, so the version in the image is never a surprise | empty, the image carries the version the project asks for |
| health_path | the route the repository serves for a health check | the readiness probe points at it, so the pod becomes ready when the application answers | `/health` |
| missing_dependencies | the modules the source requires but the manifest does not declare | the container would exit at once, so it is reported before the image is built | `[]` |
| findings | what is still missing | they are the checklist a reviewer reads before the deployment runs | `["the source requires '@supabase/supabase-js', which the manifest does not declare"]` |

#### The two names of a deployment

A deployment is identified by two names, and both of them may be left alone.

| Name | What it decides | When you change it |
| --- | --- | --- |
| Namespace | where the workload lives: the deployment, the service and the ingress are applied in it, and the observation reads the pods of it | when two applications of the same team have to live apart. The agent creates it on the local path |
| Service name | the name of the workload itself: the deployment, the service, the image repository when it is empty, and the selector `app=<name>` the observation finds the pods with | never for the same application. The name is what makes a later deployment an update of the first one |

The same pair of names always means the same workload. A new image of that
name replaces the pods of the workload, and the tunnel that carries its
address stays valid. A different name is a second workload beside the first
one, and the first one keeps running: a deployment never deletes anything.

Kubernetes accepts a lowercase name of letters, digits and dashes, and it
refuses the rest. A name with an underscore or an upper case letter is
reported while the plan is written, so a deployment never reaches the
cluster with a name the API server would reject.

On the local path the address of a workload is a tunnel on the machine of
the operator, and one port carries one address. A second deployment while
the tunnel of the first is still open cannot open a tunnel of its own, so
the agent names that reason and hands over no address, instead of the
address of the deployment that holds the port.

#### The Next step tab

The panel holds the steps that would fix the open findings, ranked by the
advisory model, the most confident one first. The agent builds the list and
the model only reorders it, so a step the agent does not know is never
carried, and the answer never holds a command of the model.

The panel refreshes itself after every action that can carry a finding: a
plan, a deployment and an observation. A step of the cluster is applied
through the same allowlist and the same approval as any other remediation,
and it needs the approver name. A step of the secret opens the panel of the
values, because the values belong to the operator. A step of the repository
shows the command to run, because the agent never edits the source of an
application.

| What the panel shows | What it means |
| --- | --- |
| the title of the step | what the agent would do |
| the badge | the confidence of the model: high, medium or low |
| the reason | why the step would fix the finding |
| the values | the keys the secret of the startup values needs |
| the command | the command of a change in the repository |

A step of the repository that carries no command shows the advice alone, and
no button: there is no command to run, because the change is in the source of
the application and the agent never makes it.

#### The Changes tab

A change of the source is a change of the repository, and the panel says
where it lands.

| Field | What it is | Why the agent needs it | Sample |
| --- | --- | --- | --- |
| Repository changes | where a change of the source lands: the working copy on this machine, a branch of the remote repository, or both | the target is a setting of the deployment, so one repository may be changed on one machine and published on another | `a working copy on this machine` |
| Approver of the change | the name of the person who accepted the change | the approval of a change of the source is not the approval of a deployment, so it carries its own name | `cavin.otieno` |

The panel shows the diff of the change after the command ran, and the button
**Publish the change** pushes it to a branch of the repository when the
target carries one. The command runs in a checkout of the source on the
machine that holds the portal and never in a cluster, and the tree of the
operator is never touched.

The same door from the command line:

```bash
deploy-agent repository-step --plan plan.json --step declare:helmet --approver cavin.otieno
```

#### The Values tab

The panel holds one field for each value the application reads before it
serves. The agent cannot invent a credential, so it names the values and the
operator supplies them. The fields are hidden inputs, and the values reach
the cluster as a secret of the namespace and nowhere else: the plan, the job
record, the audit log and the arguments of a process never carry them.

| Field | What it is | Why the agent needs it | Sample |
| --- | --- | --- | --- |
| one field per value | the value the application reads | the workload reads it from the secret of the namespace | `SUPABASE_URL` |
| Read the values from a file | a file of `KEY=value` lines | the file is read in the browser, so an operator who already has an environment file does not type the values again | `values.env` |
| Download the template | the file to fill in | it names every value the application reads and holds no value, so it can be handed to whoever fills it in | `tour-values.env` |
| Approver | the name of the person who accepted the change | the secret is a change of the cluster, and it waits for an approval | `cavin.otieno` |

Choosing the file is the whole of the upload: the file is read in the browser
and it fills the field of every value it names, and nothing is sent until the
secret is created. The panel says what the file filled and what it did not
carry, and a name the plan does not carry becomes a field of its own, because
the application may read a value the detector could not see.

**Ask for the recommendation** opens this panel when the agent names the
values as the next step, and it opens it without taking away what the operator
has already written. The fields are cleared once the secret is created,
because the values are used once.

A value that is still absent is named in the panel, and the secret is
updated by a second run. The workload is restarted as part of the same
approved change, because a container reads the values of a secret when it
starts. The secret belongs to the cluster of the path of the plan, and a plan
of the machine path has no cluster: its values are read from the environment
of the machine.

**Add a value** adds a row for a value the plan does not name, for a value
the detector cannot see. The declaration is an input of the plan, so the plan
holds it, the workload reads it and the same repository with the same inputs
generates the same artifacts. The panel says what changed, and the deployment
runs again to pick the value up.

The command line does the same, and it writes the template of the file:

```bash
deploy-agent secret-show --plan plan.json
deploy-agent secret-template --plan plan.json --output values.env
deploy-agent secret-set --plan plan.json --values-file values.env --approver cavin.otieno
```

The template holds the names of the values and no value at all:

```text
# The values the application reads before it serves.
# They belong to the service tour in the namespace apps-tour.
#
# Fill in every line and hand the file back to the portal, or run:
#   deploy-agent secret-set --plan plan.json \
#     --values-file values.env --approver <name>
#
# The file holds KEY=value lines. A line that starts with a hash is
# a comment, an empty line is ignored, and a line without a sign is
# not a value. The values reach the cluster as a secret and nowhere
# else.

SUPABASE_URL=
STRIPE_SECRET_KEY=
```

When the plan names a value that lives in Azure Key Vault, the panel also
carries the identity of the workload. **Create the Azure identity** writes
the managed identity, the federated credential that makes it trust the
cluster and the role that lets it read the vault, under the approver of
the identity. That approval is not the approval of the deployment. The
panel appears with the plan that needs it, and the identity can be created
again without changing what is already there.

#### The Findings tab

The result of the deployment sits in the panel of the deployment, under the
buttons that started it, and the record of the job is one click away. This
tab is the other reading of the same workload: after an observation it holds
the findings of the workload, the lines that prove them and the actions that
would fix them. The tab appears when the operator asks for the observation,
and the observation never takes the place of the result of the deployment.

The observation reads the workload as it is now, and the outcome of the
deployment is what happened before, so the panel says how the two fit
together. A deployment that failed while it waited for the rollout and a
workload whose pods run now is a workload that recovered on its own, and
the panel says so:

```text
The observation read 2 pods, their events and their logs, and named no
failure. The deployment failed while it waited, and the workload runs now:
it recovered on its own.
```

A reader who sees a failure above and a quiet observation below is told
what happened, instead of being left with two facts that look like a
contradiction.

A deployment that succeeded is read the other way round, and the panel
says so as well:

```text
The observation read 2 pods, their events and their logs, and named no
failure. The deployment succeeded, and the workload runs now: 2 of 2
replicas are ready and 2 of 2 were updated.
```

A workload that runs but did not roll out did not recover, and the panel
says that instead. The agent reads the rollout of the deployment as well
as the pods, because a pod that runs and is not ready keeps the rollout
from finishing and the phase of a pod says nothing about that:

```text
The observation read 3 pods, their events and their logs, and named no
failure. The deployment failed while it waited, and the rollout has not
finished now: 1 of 2 replicas are ready and 1 of 2 were updated.
```

The findings that name a rollout that did not finish:

| Finding | What it means | What to do |
| --- | --- | --- |
| pod_not_ready | a pod runs and the readiness probe does not pass, so the rollout cannot finish | read the logs of the pod; the application has to answer on the port, or the probe has to wait longer (`relax_readiness_probe`) |
| rollout_stalled | the cluster did not update every replica of the deployment | restart the rollout (`restart_rollout`), or roll the deployment back (`rollout_undo`) |
| loopback_listener | the application listens on 127.0.0.1, so the kubelet cannot reach it from the node | the change is in the repository: listen on 0.0.0.0. No change on the cluster fixes it |
| port_mismatch | the application listens on a port the readiness probe does not check | the change is in the repository: the application has to answer on the port the manifest declares |

| Field | What it is | Why the agent needs it | Sample |
| --- | --- | --- | --- |
| status | deployed or failed | the outcome of the deployment in one word | `deployed` |
| live_url | the address the workload answers on | the result of the deployment, for the developer and for the verification | `http://localhost:8080` |
| findings | the classified failures of the workload | the image could not be pulled, the container ran out of memory, the container crashed, the cluster reported a warning | `[]` after a healthy deployment |
| evidence | the lines that prove a finding | a finding without evidence is a guess | `["last terminated reason: OOMKilled", "exit code: 137"]` |
| proposed actions | the actions that would fix a finding | they come from a fixed list of six, so the agent can only propose what it is allowed to do | `["increase_memory_limit", "scale_replicas"]` |
| approved_by, approved_at | who accepted the change and when | the approval gate is the record of who let the agent change something | `cavin.otieno`, `2026-12-07T09:53:58+00:00` |
| events | every command the deployment ran | the deployment can be read without repeating it | `"wait for the rollout: kubectl --context kind-kind-deploy-agent rollout status deployment/catalog-service -n apps --timeout=180s"` |
| failures | the steps that failed | the reason the job was marked failed | `[]` |
| port_forward | the command that exposes the service | the workload is only reachable through a port forward on a local cluster | `kubectl --context kind-kind-deploy-agent port-forward service/catalog-service -n apps 8080:80` |

A finding of a workload that ran out of memory reads like this:

```text
out_of_memory   Container catalog-service-6d4f8c9b7f-2xk4q was terminated for
                exceeding its memory limit. The workload is restarted with the
                same limit, so the loop repeats.
  evidence     : last terminated reason: OOMKilled
                  exit code: 137
  actions      : increase_memory_limit, scale_replicas
```

The six actions of the list are the only changes the agent may apply to a
cluster, and each of them needs an approval:

| Action | What it does | Risk | Sample |
| --- | --- | --- | --- |
| rollout_undo | rolls the deployment back to the previous revision | low | `kubectl rollout undo deployment/catalog-service -n apps` |
| restart_rollout | restarts the pods of the deployment | low | `kubectl rollout restart deployment/catalog-service -n apps` |
| scale_replicas | raises the replica count to spread the load | medium | `kubectl scale deployment/catalog-service --replicas=3 -n apps` |
| increase_memory_limit | raises the memory limit to 1Gi and the request to 512Mi | medium | `kubectl set resources deployment/catalog-service --limits=memory=1Gi --requests=memory=512Mi -n apps` |
| relax_readiness_probe | gives the readiness probe more time, so a slow start does not keep the pod out of the rollout | medium | `kubectl patch deployment/catalog-service -n apps --type=json -p=...` |
| recreate_pull_secret | recreates the secret the cluster pulls the image with | medium | `kubectl delete secret acr-pull -n apps --ignore-not-found && ...` |

Anything that would change the application source or a cluster-wide
resource is deliberately absent from that list: such a change is proposed
as a patch for a person to review, never applied by the agent.

#### A worked example

The form filled in for the catalogue service on the local path, the plan it
returned and the record of the deployment:

```json
{
  "id": "59d5e4ecb169",
  "request": {
    "service_name": "catalog-service",
    "target": "local",
    "namespace": "apps",
    "image_repository": "catalog-service",
    "image_registry": "localhost:5000"
  },
  "stack": {
    "language": "dotnet",
    "framework": "dotnet",
    "runtime_version": "net9.0",
    "package_manager": "nuget",
    "port": 8080,
    "build_command": "dotnet publish -c Release -o /app",
    "start_command": "dotnet CatalogService.dll",
    "base_image": "mcr.microsoft.com/dotnet/sdk:9.0",
    "evidence": ["catalogservice.csproj", "health route /health"],
    "confidence": "high",
    "health_path": "/health",
    "missing_dependencies": []
  },
  "findings": []
}
```

```json
{
  "id": "2c07cc6b5c36",
  "plan_id": "59d5e4ecb169",
  "status": "deployed",
  "build_status": "completed",
  "build_result": "succeeded",
  "live_url": "http://localhost:8080",
  "findings": [],
  "approved_by": "cavin.otieno",
  "events": [
    "build the image: docker build -t localhost:5000/catalog-service:20261207095321-38f9fd -f /tmp/deploy-agent-source-t99frnbk/source/Dockerfile.agent /tmp/deploy-agent-source-t99frnbk/source",
    "push the image to the registry: docker push localhost:5000/catalog-service:20261207095321-38f9fd",
    "create the namespace: kubectl --context kind-kind-deploy-agent create namespace apps",
    "apply the manifests: kubectl --context kind-kind-deploy-agent apply -f /tmp/deploy-agent-local-aa4hy0hh/k8s",
    "read back the memory limit: kubectl --context kind-kind-deploy-agent get deployment catalog-service -n apps -o jsonpath={.spec.template.spec.containers[0].resources.limits.memory}",
    "wait for the rollout: kubectl --context kind-kind-deploy-agent rollout status deployment/catalog-service -n apps --timeout=180s"
  ],
  "extra": {
    "mode": "local",
    "namespace": "apps",
    "cluster": "kind-deploy-agent",
    "context": "kind-kind-deploy-agent",
    "port_forward": "kubectl --context kind-kind-deploy-agent port-forward service/catalog-service -n apps 8080:80"
  }
}
```

The image tag carries the time of the run, so every record differs there,
and the image is named after the plan it belongs to.

## The two credentials of the portal

The page carries two credentials, and they guard two different doors. The
**portal token** opens the API of the agent itself: it says who may drive
the agent. The **repository token** opens the source host: it says whether
the agent may read the code.

| Credential | What it opens | Where it is read | Where it is kept |
| --- | --- | --- | --- |
| Portal token | the API of the portal: the plans, the jobs, the observation, the remediation | `DEPLOY_AGENT_PORTAL_TOKEN` in the environment file | in the browser, so the field is filled in once |
| Repository token | the source of the application, when it is private | the Repository token field of the form, or `--token-env` on the command line | in the field of the form alone, and in no file |

### The portal token

Set it when the portal listens on more than the loopback interface:

```bash
DEPLOY_AGENT_PORTAL_TOKEN=your-token
```

Restart the portal after the change, then paste the same value into the
**Portal token** field of the header of the page. The browser keeps it under
`portal-token` and sends it as an `Authorization: Bearer` header on every
call. The health endpoint stays open, so a probe still sees whether the
portal answers.

A call without the header is refused with 401, and the answer names the
portal token as missing or wrong. Two values have to agree: the one in the
environment file and the one in the browser. The browser keeps the value it
had until the field is changed, so a rotated token is refused until the
field is filled in again.

```bash
deploy-agent doctor
```

The report says `portal token : required by the portal` when the token is
set and `portal token : not required` when it is not. It never prints the
value.

### The repository token

The repository token reads the source of the application. It is needed for
a private repository only; a public one is read without it.

In the portal it is typed into the **Repository token** field of the form,
next to the address. The browser does not keep it, so the credential is
gone when the page is reloaded. It travels with the request that checks
the repository and with the clone, and it never enters the plan, the job
record, the ledger, the audit log or the arguments of a process.

On the command line the token is never typed. `--token-env` names the
variable that holds it:

```bash
export GITHUB_TOKEN=...
deploy-agent plan --repo https://github.com/octocat/Hello-World \
  --token-env GITHUB_TOKEN --target local --service hello-world
```

When the field of the form is empty, the credential of the environment file
is used: `BITBUCKET_APP_PASSWORD` for a Bitbucket address and `GITHUB_TOKEN`
for a GitHub one. A credential that travels with a request replaces the
configured one for that request alone.

A Bitbucket address accepts the Atlassian API token together with the
static user `x-bitbucket-api-token-auth`, so the token of the environment
file serves as the repository token as well.

Rotate a credential when it expires: replace the value in the environment
file for the command line, or type the new value into the field of the
form. The portal token is rotated in the environment file and in the field
of the header.

## The history of the deployments

Every deployment is written to the ledger when it changes, so the history
survives the process that ran it. The ledger is an append-only file with one
line per change, and the line holds the state of the workload and the inputs
of the plan. It holds no value of the application and no credential.

```bash
deploy-agent deployments
deploy-agent deployments --service catalog-service --target local --status failed
deploy-agent deployment-show --id 08faedca2fdb
```

The file is `state/deployments.jsonl` next to the command, and
`DEPLOY_AGENT_DEPLOYMENT_LEDGER` moves it elsewhere. The portal reads the
same file, so the page and the command line tell the same story.

A deployment that failed keeps its reason, and a deployment that succeeded
keeps the address with the answer of the probe. Every row also keeps the
commit the agent deployed: the short hash and the subject of the commit of
the checkout, read when the source is read. A branch name does not say
which code went out, so the commit says it. A source that is a folder
without a checkout holds no commit, and the row carries none.

The findings of the
deployments of a service are grouped, and a finding that repeats is a
problem of the service rather than of one run.

A branch of the repository can hold an environment of its own, with its own
namespace, its own address and its own image:

```bash
deploy-agent environment --plan plan.json --branch agent/20260714-abc123
deploy-agent local-deploy --plan environment-plan.json
```

The deployment of the environment is a deployment of its own, so it needs an
approval of its own, and the approval of the change stays separate from it.
The production environment is not touched while the branch is tested.

## Any repository address

Every team brings the address of its own repository. The agent reads the
provider from the address, so the same command works for both hosts:

```bash
deploy-agent validate-repo --repo https://bitbucket.org/oumacavin/hello-world
deploy-agent validate-repo --repo https://github.com/octocat/Hello-World
```

The answer names the provider, the repository, the branch it publishes and
whether the credential may read it.

| Answer | What it means | What to do |
| --- | --- | --- |
| access: yes | the repository can be read | continue with the plan |
| the host ... is not supported | the address names a host the platform does not read | check the address |
| HTTP 404 | the repository does not exist, or the credential cannot read it | check the name and the scope of the token |
| HTTP 401 | the token was refused | the token is expired or was revoked |
| Bitbucket credentials are not configured | no credential was found | export BITBUCKET_APP_PASSWORD or add a token to the request |

A private repository needs a credential that travels with the request:

```bash
export GITHUB_TOKEN=...
deploy-agent plan --repo https://github.com/octocat/Hello-World \
  --token-env GITHUB_TOKEN --target local --service hello-world
```

In the portal the token is typed into the password field of the form. It is
used for the check and for the clone, and it is not stored: the plan that is
written to disk carries no credential.

Rotate a token that was ever pasted into a chat, a ticket or a commit. The
old token stays usable until it is revoked in the settings of the provider.

### What the plan checks before the image is built

Two checks read the repository, because both of them stop a deployment
that would otherwise wait for a rollout that never comes:

| Finding | What it means | What to do |
| --- | --- | --- |
| the source requires a module the manifest does not declare | the image installs another package and the container exits at once | add the module to the manifest, or require the one the manifest declares |
| the repository serves no health route | the readiness probe checks that the port answers, not a path | nothing to do; the pod becomes ready when the process listens |
| the source binds the application to 127.0.0.1 | the kubelet cannot reach the process from the node, so the readiness probe never passes and the rollout cannot finish | the change is in the repository: listen on 0.0.0.0 |
| the start command listens on another port than the probe | the port of the command is the port that serves, and the probe has to check it | the agent reads the port of the start command and probes it; the plan says which port it checks |
| the start command runs a tool of the project with npx | the prune of the development dependencies takes the tool away, and the container starts without it | the agent keeps the development dependencies in the image and says so in the plan |

A repository that serves a health route is probed on that route, so the
route is read from the source:

```text
  readinessProbe:
    httpGet:
      path: /api/health
      port: 3000
```

A repository that serves none is probed on the port, because a path it
does not answer would keep the pod from ever becoming ready:

```text
  readinessProbe:
    tcpSocket:
      port: 3000
```

## Bitbucket repositories

The oumacavin workspace holds the repositories of the platform:

| Repository | Purpose |
| --- | --- |
| oumacavin/deployment-workspace | the generated Dockerfile, pipeline and manifests, one folder per application |
| oumacavin/ai-deployment-agent | the agent itself, mirrored from GitHub |

The application repositories are not here. A team brings the address of its
own repository, on Bitbucket or on GitHub, and the agent only reads it: it
clones the source, detects the stack and throws the checkout away. The
agent never writes to a repository of a developer, so a team needs no
repository in this workspace and no access to it.

The oumacavin/hello-world and oumacavin/catalog-service repositories are the
sample applications the proof of concept deploys, one on Node.js and one on
ASP.NET Core, and they stay samples.

## Bitbucket credentials

Create an Atlassian API token in account settings, choose the Bitbucket app and
grant read:repository:bitbucket, write:repository:bitbucket,
admin:repository:bitbucket and read:workspace:bitbucket. The admin scope is
only needed when the agent creates the repository through the API.

```bash
cp .env.example .env
```

```bash
BITBUCKET_WORKSPACE=oumacavin
BITBUCKET_REPOSITORY=hello-world
BITBUCKET_APP_PASSWORD=your-api-token
BITBUCKET_AUTH=bearer
BITBUCKET_USERNAME=x-bitbucket-api-token-auth
```

Only `BITBUCKET_APP_PASSWORD` is required. The workspace defaults to
`oumacavin` and the repository slug comes from the repository URL of the
request, so the agent is configured as soon as the token is present. Confirm
what the agent found:

```bash
deploy-agent doctor
```

The report states whether a token is present without printing it.

The values that the example file ships with are treated as absent. A file that
was copied from the example and not filled in never turns into a context name
or a token in a request, and the agent reports the setting as missing instead.

They are also removed from the environment before the agent runs anything. A
placeholder that reaches a child process does more harm than a missing value:
kubectl that inherits a kubeconfig path which does not exist reads no
kubeconfig at all, falls back to a context named default and reports a cluster
at localhost:8080 that was never there.

Create the repositories in the workspace, then push the sample application:

```bash
deploy-agent repo-create --repository hello-world --workspace oumacavin
deploy-agent repo-create --repository deployment-workspace --workspace oumacavin

deploy-agent repo-clone --repo https://bitbucket.org/oumacavin/hello-world \
  --destination ../hello-world
cd ../hello-world
git config user.name "OumaCavin"
git config user.email "cavin.otieno012@gmail.com"
git add . && git commit -m "feat(app): add hello world sample service for the proof of concept"
git push -u origin main
```

The clone carries the credential through an askpass helper, so the token
reaches neither the address of the clone nor the history of the shell. The
push reads it from the environment, so load the environment file before it:

```bash
set -a; . ./.env; set +a
```

### The token stays out of the outputs

The API token of Bitbucket is read from the environment file and it is used
for one thing: it reads the source. It never reaches the audit trail, the
history of the deployments, a plan, the record of a job, an artifact, the
terminal or the arguments of a process.

The check of the repository keeps that rule:

```bash
python3 scripts/check_repo_hygiene.py
```

It reads every tracked file and the whole history, and it reports a file
that carries the credential of the environment. It names the file and the
variable, never the value:

```text
FAIL config/settings.py: carries the credential of BITBUCKET_APP_PASSWORD
```

A token that was published once, in a commit, in a log or in a chat, has to
be rotated. The check reports the leak, and the rotation is the only thing
that removes it.

## The virtual machine path

The machine path runs the container on a virtual machine. The agent builds
the image, pushes it to a registry the machine can pull from, copies a
compose file to the machine and starts the container there.

### The configuration

```bash
DEPLOY_AGENT_VM_HOST=203.0.113.10
DEPLOY_AGENT_VM_USER=deploy
DEPLOY_AGENT_VM_PORT=22
DEPLOY_AGENT_VM_IDENTITY_FILE=/root/.ssh/id_ed25519
DEPLOY_AGENT_VM_REGISTRY=registry.example.com
DEPLOY_AGENT_VM_DIRECTORY=/opt/deploy-agent
DEPLOY_AGENT_VM_RUNTIME=docker
```

The private key stays outside the repository: only its path is configured,
so no secret reaches a command line. The host key of the machine is
accepted the first time and refused when it changes, so the agent cannot
be redirected to another machine.

The registry is not optional. The machine pulls the image from it, so an
image that was never pushed cannot reach the machine.

### The deployment

```bash
deploy-agent plan --repo <address> --target vm \
  --service checkout --registry registry.example.com --output plan.json

deploy-agent vm-deploy --plan plan.json --approver cavin.otieno --output job.json
```

The plan of that path carries the container file and a compose file, and
no Kubernetes manifests. The command reports the live address of the
application when the container runs:

```text
"live_url": "http://203.0.113.10:3000"
```

Add `--dry-run` to see every command before anything is executed, and
`--host` to reach a machine other than the one of the profile.

## A value that lives in Azure Key Vault

A value the application reads does not have to be typed. When it lives in
Azure Key Vault, the operator names the place of it and the cluster syncs
it with the Key Vault CSI driver, so the value never reaches the browser,
the plan, the ledger, the audit log or the machine of the operator.

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/tour --target cloud --keyvault-reference STRIPE_SECRET_KEY=tour-vault.vault.azure.net/stripe-secret
```

The reference is written as NAME=VAULT/SECRET and it takes the version of
the secret as a third part:

```text
STRIPE_SECRET_KEY=tour-vault.vault.azure.net/stripe-secret/abc123
```

| What it needs | Why | Where it comes from |
| --- | --- | --- |
| the Key Vault CSI driver on the cluster | the driver reads the vault and syncs the secret into the namespace | the add-on of the AKS cluster, or the manifest of the provider |
| a workload identity | the driver has no credential of its own, it reads the vault as the workload | the identity of the workload, created by the identity step below |
| the secret in the vault | the value the application reads | the vault of the team |

The manifests carry a SecretProviderClass for every reference, and the pod
names the identity it reads the vault with. The values that do not come
from the vault keep their own secret, and the panel of the values asks for
those alone.

The agent does not install the driver, so the plan checks it and says what
it found:

```text
the cluster carries the Key Vault CSI driver, so the values of the vault
are synced into the namespace
```

or, when the cluster carries no SecretProviderClass:

```text
the cluster carries no SecretProviderClass, so the Key Vault CSI driver is
missing and the values of the vault will not arrive
```

The observation reads the secrets of the namespace and names every value
the workload did not receive. A value of the operator that the secret does
not carry is named as missing, and a value of the vault that the driver did
not sync is named with the secret and the version of the vault it came
from. The evidence carries the time of the last sync of the driver, so a
reader sees whether the vault was read at all.

Rotation has two owners. A value of the operator is rotated by running the
secret command again:

```bash
deploy-agent secret-set --plan plan.json --values-file values.env --approver cavin.otieno
```

The secret is rendered and applied, so a secret that is already there is
updated and never refused, and the workload is restarted by the same
approved change. A value of the vault is refreshed by the driver, which
polls the vault on the schedule of its installation; the agent reads the
time of the last sync out of the status of the pod and never schedules a
rotation of its own.

The reference belongs to the cloud path. The local and machine paths carry
no driver, so a reference there is refused while the plan is written:

```text
error: the Key Vault reference belongs to the cloud path: the Key Vault CSI
driver syncs the value into the namespace, and the local and machine paths
carry no driver to sync it
hint: Build the plan with --target cloud, or supply the value in the panel
of the values instead.
```

## The identity of the workload

The driver has no credential of its own: it reads the vault as the
workload, so the workload needs an identity that the cluster trusts. The
agent creates the objects of that identity, under an approval of its own.

```bash
# the dry run names the objects and writes nothing
deploy-agent azure-identity --plan plan.json --dry-run

# the step itself
deploy-agent azure-identity --plan plan.json --approver cavin.otieno
```

| What it writes | Why | Where it stands |
| --- | --- | --- |
| the managed identity | the workload has an identity of its own | the group of the cluster, named after the service |
| the federated credential | the identity trusts the issuer of the AKS for one subject only | under the identity, named with the namespace |
| the role assignment | the identity reads the secrets of the vault and nothing else | on the vault, named after the principal, the role and the scope |

Every object is written with a call that creates or reads, so the step runs
again without changing what is already there. The name of the role
assignment is derived from the principal, the role and the scope, so a
second run does not create a second assignment.

After the step the plan is rendered again. The manifests carry the service
account of the workload, the pod runs as it and names the client id of the
identity:

```yaml
# k8s/service-account.yaml
apiVersion: v1
kind: ServiceAccount
metadata:
  name: tour-identity
  namespace: apps-tour
  annotations:
    azure.workload.identity/use: "true"
```

Publish the artifacts and deploy, and the pod runs as that service
account. The step is not part of the deployment, and the portal asks for
the approver of the identity in the panel of the values.

The credential of the agent comes from the environment file:

```bash
AZURE_TENANT_ID=...
AZURE_CLIENT_ID=...
AZURE_CLIENT_SECRET=...
AZURE_SUBSCRIPTION_ID=...
AZURE_RESOURCE_GROUP=...
AZURE_CLUSTER_NAME=...
```

It needs the role of the resource manager on the group of the cluster. The
secret of it travels in the body of the token request and never in the
address of one, and it never reaches a plan, an artifact, the ledger, the
audit log or a log of the portal.

### The cluster signs no token

A cluster that signs no token cannot be trusted by an identity, so the
agent refuses to create one and says what to do:

```text
error: the cluster signs no tokens for a workload identity: the OIDC issuer
of the AKS is off. Turn it on in the cluster, with 'az aks update
--enable-oidc-issuer'.
```

```bash
az aks update --resource-group <group> --name <cluster> --enable-oidc-issuer
```

### The credential is not configured

The step needs its own credential, and it is refused with the names of the
values that are missing:

```text
error: the credential of Azure Resource Manager is not configured
hint: Set AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_CLIENT_SECRET,
AZURE_SUBSCRIPTION_ID, AZURE_RESOURCE_GROUP and AZURE_CLUSTER_NAME in the
environment file next to the command, and run 'deploy-agent doctor' to see
what the agent found.
```

### The step waits for its own approval

The identity is a change of a shared system, so it has its own approval and
it is not the approval of the deployment:

```text
error: the Azure identity needs the name of the person who approved it
```

## The advisory language model

The model is optional. The agent plans, deploys, observes and remediates
without it, and every artifact comes from the deterministic templates.

When it is configured, the model reviews every plan against the rules of
the agent before the deployment runs, and it explains a failure after it.
Both steps are advisory: the artifacts, the findings and the cluster are
the ones the reviewed code produced.

The provider is a choice, and every provider speaks its own protocol, so the
agent implements the request of each one it names:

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
names the provider that is configured and nothing more.

A provider the agent does not implement is refused when it starts, and the
answer names the providers it knows. The provider is detected from the
endpoint when LLM_PROVIDER is not set, so an Azure, an Anthropic, a Gemini
or an Ollama endpoint is read as the provider of that endpoint.

To use Azure OpenAI, put these four values in the environment file:

```bash
LLM_PROVIDER=azure
AZURE_OPENAI_API_BASE=https://your-resource.openai.azure.com
AZURE_OPENAI_API_KEY=your-api-key
AZURE_OPENAI_API_VERSION=2025-01-01-preview
AZURE_OPENAI_DEPLOYMENT_NAME=gpt-4.1
```

The CHAT_ENDPOINT, CHAT_KEY, CHAT_DEPLOYMENT, CHAT_VERSION and CHAT_MODEL
names are read as well, so an environment that already describes the
resource needs no extra variables.

Check what the agent found:

```bash
deploy-agent doctor
```

```text
  language model   : azure, deployment gpt-4.1, ready
```

Then call the endpoint once, to prove that the key, the endpoint, the
deployment and the api version answer:

```bash
deploy-agent model-check
```

```text
  language model   : azure, deployment gpt-4.1
  endpoint         : https://your-resource.openai.azure.com
  the endpoint answered: ok
```

The probe carries a fixed prompt and nothing else: no repository content, no
cluster data and no credential in the output. It changes nothing and exits
with a non-zero status when the endpoint does not answer, so it can gate a
script.

A deployment that never calls the endpoint costs nothing, and the model is
called once per observation, to explain the findings. It never selects a
remediation and never writes an artifact, so a wrong answer cannot change
what the agent does.

## Azure App Configuration

The agent reads its configuration from the process environment and from the
local environment file. A store of Azure App Configuration can hold the same
variables, so one place holds the credentials of every tool:

```bash
AZURE_APP_CONFIG_CONNECTION_STRING=Endpoint=https://your-store.azconfig.io;Id=...;Secret=...
```

The keys of the store carry the names of the variables of the agent, for
example BITBUCKET_APP_PASSWORD, AZURE_DEVOPS_PAT and AZURE_OPENAI_API_KEY.
Only the variables the agent understands are taken from the store, and a
value that is already in the environment always wins:

| Source | Priority |
| --- | --- |
| the shell | highest |
| the environment file | middle |
| Azure App Configuration | lowest |

AZURE_APP_CONFIG_LABEL selects a label of the store, and
AZURE_APP_CONFIG_API_VERSION the version of the data plane. The report says
whether the store answers:

```bash
deploy-agent doctor
```

```text
  config store     : reachable, 6 variables the agent uses
```

## Safety switches

`DEPLOY_AGENT_PORTAL_TOKEN` protects the portal. The portal creates
pipelines and applies remediations, so a portal that is reachable from
another machine asks for a token:

```bash
DEPLOY_AGENT_PORTAL_TOKEN=your-token
```

Every call then carries an Authorization header, and the form of the portal
asks for the token. The health endpoint stays open, so a probe can still see
whether the portal answers.

`DEPLOY_AGENT_DRY_RUN=true` makes the agent refuse every change to a
shared system. It creates no pipeline and applies no remediation, and it
says so instead of failing quietly:

```bash
deploy-agent execute --plan plan.json --approver cavin.otieno
```

```
error: the agent is in dry run mode
hint: DEPLOY_AGENT_DRY_RUN is set, so nothing is changed. Remove the line
from the environment file, or set it to false, and retry.
```

Set it to false when you want the agent to act. The switch is off by
default.

## Where a change of the source lands

The switches of the repository decide where a change of the source lands,
and a target that the enabled modes do not allow is refused when the agent
starts.

```bash
DEPLOY_AGENT_REPOSITORY_CHANGE_TARGET=both
DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED=true
DEPLOY_AGENT_REPOSITORY_REMOTE_PROVIDER=bitbucket
DEPLOY_AGENT_REPOSITORY_BRANCH_PREFIX=agent/
```

The checkouts the agent changes live under `DEPLOY_AGENT_WORK_DIR`, one
folder per plan, and the folder of the checkout is named by
`DEPLOY_AGENT_REPOSITORY_SOURCE_DIR`. The approval of a change cannot be
turned off: `DEPLOY_AGENT_REPOSITORY_REQUIRE_APPROVAL=false` is refused.

The two modes are needed for two different things. The command of a step
runs in the working copy of the machine, so
`DEPLOY_AGENT_REPOSITORY_LOCAL_ENABLED` is needed whatever the target is.
A branch of the remote repository is needed to publish a change, so
`DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED` is needed for the targets
`remote` and `both`. A plan may name a target the configuration does not,
and the modes still decide where the change lands: the agent refuses the
change and names the setting to change.


## Azure DevOps setup

### In the browser, once

#### 1. The organization

Create the organization at [dev.azure.com](https://dev.azure.com) with a
Microsoft account. The name you choose is part of its address:

```text
https://dev.azure.com/<organization>
```

That name is the `AZURE_DEVOPS_ORG` value. It cannot be changed later, so
choose it once and keep it in the environment file. The REST API starts at
the project level, so the organization itself is the one step the browser
owns: the agent creates the project and the connections, not the
organization.

The free tier of every organization carries the first five users with a Basic
license, one Microsoft-hosted pipeline job with 1,800 minutes a month, one
self-hosted job with unlimited minutes, unlimited private Git repositories and
2 GiB of Artifacts. Nothing has to be bought for this project. The prices
after the free tier are on the
[pricing page](https://azure.microsoft.com/en-us/pricing/details/devops/azure-devops-services/).

Two of those grants differ in what they ask for. The free self-hosted job
is granted automatically. The free Microsoft-hosted minutes need billing set
up, which means linking a valid Azure subscription to the organization;
that subscription is also where anything beyond the free tier is billed. A
pipeline that runs on the self-hosted agent of your machine, which is the
shape of the local path, needs neither.

#### 2. The personal access token

1. Sign in to `https://dev.azure.com/<organization>`.
2. Open the user settings icon in the top right corner, then
   **Personal access tokens**, then **+ New Token**.
3. Give the token a name that says what it is for, for example
   `deployment-agent`, select the one organization, and set the expiry.
4. Choose these four scopes and nothing else:

   | Scope in the interface | Code | Why the agent needs it |
   | --- | --- | --- |
   | Project and team (read, write, and manage) | `vso.project_manage` | creating the target project |
   | Service endpoints (read, query, and manage) | `vso.serviceendpoint_manage` | creating the three service connections |
   | Build (read and execute) | `vso.build_execute` | creating and running the pipeline |
   | Project and team (read) | `vso.project` | reading the projects and the connections |

   The scope names are the ones the interface shows. The codes are the values
   an administrator allow list expects.
5. Press **Create** and copy the token. The value is shown once and never
   again, so put it in the environment file straight away.

#### 3. The environment file

```bash
AZURE_DEVOPS_ORG=your-organization
AZURE_DEVOPS_PROJECT=DeploymentPlatform
AZURE_DEVOPS_PAT=your-personal-access-token
```

The project name in the file is the name the agent creates. Keep the two the
same.

#### 4. The check that the token works

```bash
deploy-agent project-list
```

The command makes one call to the organization and prints the projects it can
see. An empty list is the correct answer for a new organization, because the
project has not been created yet. A refusal means the organization name or
the token is wrong.

#### 5. When the token expires

The interface offers a maximum lifetime of one year and commonly offers 90
days. An organization that is backed by Microsoft Entra also makes a token
inactive when it is not used to sign in for 90 days. When the cloud path
stops working, create a new token and replace the value in the environment
file. Nothing else has to change, and the old token keeps working until it
is revoked in the personal access token list.

### The project and the three service connections

The agent creates the project and the connections over the REST API, so no
further browser work is needed:

```bash
deploy-agent project-create --name DeploymentPlatform --description "Deployment target"
deploy-agent service-connection-create --type bitbucket --name bitbucket-cloud
deploy-agent service-connection-create --type dockerregistry --name acr-service-connection
deploy-agent service-connection-create --type kubernetes --name kubernetes-service-connection --namespace apps
```

Every secret is read from the environment, never from the command line:

| Connection | Values the agent reads |
| --- | --- |
| Bitbucket Cloud | BITBUCKET_EMAIL and BITBUCKET_APP_PASSWORD |
| Docker Registry | AZURE_CONTAINER_REGISTRY_USERNAME and AZURE_CONTAINER_REGISTRY_PASSWORD |
| Kubernetes | the kubeconfig at KUBECONFIG, or the path given to --kubeconfig |

Azure DevOps accepts an Atlassian account email together with an API token for
a Bitbucket Cloud connection, which keeps the browser based OAuth consent out
of the setup. Ask the organization what it expects before creating anything:

```bash
deploy-agent service-connection-types --type dockerregistry
```

Add --dry-run to any connection command to print the payload, with every
secret replaced, without creating anything.

### The workspace repository

One workspace repository holds the artifacts of every application the
platform deploys. The repository may sit in Azure Repos, which is the
default, or in the oumacavin Bitbucket workspace when the plan is built
with --workspace-repo-type bitbucket. Either way it is created once:

```bash
deploy-agent repo-create --repository deployment-workspace --workspace oumacavin
```

Every application lives in a folder of its own inside that repository, and
the folder is the name of the service unless the plan states another one
with --workspace-path. The pipeline definition is published under the same
path, so two applications never overwrite each other:

```text
deployment-workspace/
  checkout/
    Dockerfile
    azure-pipelines.yaml
    k8s/deployment.yaml
    k8s/service.yaml
  billing/
    Dockerfile
    azure-pipelines.yaml
    k8s/deployment.yaml
    k8s/service.yaml
```

```bash
deploy-agent publish --plan plan.json --destination ../deployment-workspace
```

The command prints the folder it wrote to, for example
"published 4 files to ../deployment-workspace/checkout". Commit the folder
and push it: Azure DevOps reads the definition from the repository, so the
pipeline is created against the file that is there.

Two teams that use the same service name state their own folder:

```bash
deploy-agent plan --repo <address> --service checkout \
  --workspace-path team-a/checkout ...
```

Accepted when `deploy-agent service-connection-list` shows the three
connections.

### Reaching a local cluster from the pipeline

An Azure DevOps hosted agent cannot reach a kind cluster on a laptop. Two
options close that gap without a cloud subscription:

- Run a self-hosted agent on the machine that holds the cluster and point the
  pipeline at it. The pipeline then reaches kind and a local registry.
- Keep the pipeline on the hosted agent and deploy to a cluster that is
  reachable from the internet, for example AKS.

With a local registry the container registry connection points at
http://localhost:5000, and the pipeline pushes the image there before the
deployment stage applies the manifests.

## The live URL

A deployment is only done when the application answers, and the agent waits
for it. The address it hands over works at the moment it hands it over.

| Path | What the agent does | What you get |
| --- | --- | --- |
| local | it opens the tunnel to the service and waits for the application to answer on it | `http://localhost:8080`, live, with the tunnel open |
| cloud | it waits for the run to complete and then for the address of the ingress to answer | `https://app.example.com`, live, or a warning that names the reason |
| machine | it waits for the container to answer on its port | `http://203.0.113.10:3000`, live |

The tunnel of the local path belongs to the agent. It keeps running after the
command ends, so the address stays live, and the command that stops it is
printed with the address:

```text
The workload is running and answers at:

  http://localhost:8080

  the tunnel that carries it runs until you stop it: kill 4321
```

When the application does not answer, the agent says so and names the reason,
and the job carries a finding that says the same:

```text
live_url_not_live   The workload was deployed, but http://localhost:8080 does
                    not answer: ConnectError: connection refused. The
                    application may still be starting, or it may have exited.
```

The same address is what the verification asks, so a deployment that is
verified is one that answered:

```bash
deploy-agent verify --plan plan.json --destination ../deployment-workspace --url http://localhost:8080/
```

One address per port is enough: a tunnel that is already open is used as it
is, and a second deployment of the same application does not need a second
tunnel.

## A public address with ngrok

The local path reaches the application through a tunnel on the machine of
the operator, and `http://localhost:8080` is only reachable there. An ngrok
tunnel carries the same port to the internet, so a colleague without access
to the machine can open the application.

The agent never starts ngrok and never reads its authtoken. The script
opens the tunnel, and the agent reads the address ngrok publishes and hands
it over when the application answers on it.

### The steps

1. Install ngrok and give it an authtoken. A free account is enough:
   https://dashboard.ngrok.com

   The install needs no root when the binary goes into the home directory:

   ```bash
   curl -s https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-amd64.zip -o /tmp/ngrok.zip
   unzip -q /tmp/ngrok.zip -d "$HOME/.local/bin" && chmod +x "$HOME/.local/bin/ngrok"
   export PATH="$HOME/.local/bin:$PATH"
   ```

   Put the last line in the shell profile, so the binary stays on the PATH.
   A system wide install is the same download with root:

   ```bash
   sudo unzip -q /tmp/ngrok.zip -d /usr/local/bin
   ```

   The token is a credential, so it lives in the configuration of ngrok or
   in the environment of the operator, and never in this repository:

   ```bash
   ngrok config add-authtoken <your token>
   ```

2. Deploy the application. The agent opens its own tunnel to the workload,
   on port 8080:

   ```bash
   deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent --output job.json
   ```

3. Carry the port to the internet:

   ```bash
   ./scripts/setup_ngrok.sh
   ```

   ```text
   ==> starting the tunnel to port 8080

   The application is reachable at:

       https://tidy-river-42.ngrok-free.app
   ```

4. Read the address at any time:

   ```bash
   deploy-agent public-url
   ```

5. Share the address. The job record carries both of them: the local one in
   `live_url_local` and the public one in `live_url_public`.

6. Stop the tunnel when it is not needed:

   ```bash
   ./scripts/setup_ngrok.sh --stop
   ```

### What the agent does with it

| | |
| --- | --- |
| the agent reads | the address of the tunnel that forwards to the port of the local path, from the local API of ngrok on port 4040 |
| the agent hands over | the public address when the application answers on it, and the local address when the public one does not answer |
| the agent never reads | the authtoken of ngrok, which stays in the configuration of ngrok or in the environment |

The tunnel and the agent forward the same port, so the tunnel carries the
workload. `DEPLOY_AGENT_NGROK_API_PORT` moves the local API of ngrok when
it does not answer on 4040.

### What to expect

- The address of the free plan changes every time the tunnel starts. A
  fixed address needs a reserved domain, which the paid plan carries.
- The address answers only while both tunnels run: the tunnel of ngrok and
  the port forward of the agent. A deployment that ends stops the address.
- The first browser visit may show the warning page of ngrok, which asks
  for a click before it shows the application.
- The application is on the internet now, so its own rules apply: the CORS
  list of the application decides which sites may call it from a browser,
  and the rate limit of the application counts the traffic of everybody.

## A change in the repository

A cause that lives in the source is fixed by a change of the repository.
The agent never runs that change in a cluster: the cluster runs the image,
and the image is built from the source. The command therefore runs in a
checkout of the source on the machine that runs the agent.

### The steps

1. Read the finding. The recommended next step names the step and the
   command: `npm install helmet --save`.
2. Run it in the checkout of the source, under the approval of the person
   who accepted the change:

```bash
deploy-agent repository-step --plan plan.json --step declare:helmet --approver cavin.otieno
```

3. Read the diff. It names every file the change touches, and the modules
   that were installed stay out of it, because the image installs them again.
4. Land the change where the target says:

   - `local`: a person commits and pushes the working copy.
   - `remote`: the agent pushes a branch for the review of the diff.
   - `both`: the working copy is kept and the branch is pushed.

```bash
deploy-agent repository-step --plan plan.json --publish --approver cavin.otieno
```

5. Deploy again. The image is built from the working copy, so the workload
   picks the change up.

### The rules

- The command is rebuilt by the agent from the name of the module the
  source requires. A step the model named never carries a command of its
  own, and the name is checked before it reaches a command line.
- The approval of a change is not the approval of a deployment. A change
  needs the name of the person who accepted it, and the name is written to
  the audit trail with the command that ran.
- The tree of the operator is never touched. The agent works in a copy of
  the source under its own folder, and the copy carries the remote of the
  source, so a branch goes to the repository the source came from.
- A credential never reaches the arguments of a process. The push reads it
  from the environment through a helper of git, and a remote that is a folder
  of the machine needs none.

### When it refuses

```text
error: a branch of the remote repository is not available
hint: Set DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED to true, or choose the
target local for this deployment.
```

The target of the deployment is a setting of the operator, and a target
that the enabled modes do not allow is refused when the agent starts.

## Publish, execute, observe

```bash
deploy-agent plan --repo <bitbucket-url> --target cloud --service hello-world \
  --namespace apps --image-repository helloworld --host app.example.com \
  --workspace-repo oumacavin/deployment-workspace \
  --workspace-repo-type bitbucket \
  --source-endpoint bitbucket-cloud --registry-endpoint acr \
  --cluster-endpoint aks --output plan.json

deploy-agent repo-clone --repo <workspace-url> \
  --destination ../deployment-workspace
deploy-agent publish --plan plan.json --destination ../deployment-workspace
git -C ../deployment-workspace add . && git -C ../deployment-workspace commit -m "feat(pipeline): add generated deployment pipeline"
git -C ../deployment-workspace push

deploy-agent execute --plan plan.json --approver cavin.otieno --output job.json
deploy-agent observe --job job.json --plan plan.json --output job.json
```

The project and the three service connections have to exist before the
pipeline is created, and the artifacts have to be pushed before it is
created, because Azure DevOps reads the definition from the repository. The
push reads the credential from the environment, so load the environment file
before it:

```bash
set -a; . ./.env; set +a
```

The observation needs the plan as well as the job. A new process holds the
plan only when the file is given, because the plan names the namespace and
the service the observation reads.

The observe step prints the findings and the proposed remediation actions, and
the command that applies each of them. A remediation runs only with an
explicit approver:

```bash
deploy-agent remediate --job job.json --plan plan.json \
  --action increase_memory_limit --approver cavin.otieno
```

## Verify the deployment

The deployment is not finished when the pods are running. The agent checks
that the workload answers and that the repository generates the same
artifacts again, and it reports what it found:

```bash
deploy-agent verify --plan plan.json --destination ../deployment-workspace \
  --url http://localhost:8080/
```

The check that the repository reproduces the plan builds the plan a second
time from a fresh clone of the repository and compares every artifact with
the first one. The image tag is left out, because it carries the time of the
plan and is the identity of a deployment rather than a part of the result.

The check that the committed files are the artifacts of the plan compares
the files of the checkout of the workspace repository with the plan, so a
file that was edited by hand after the publication is reported.

The command exits with a non-zero code when a check fails.

## Troubleshooting

| Symptom | Cause | Action |
| --- | --- | --- |
| The agent reports that the Bitbucket client is not configured | no credential was found in the shell or in the environment file | add `BITBUCKET_APP_PASSWORD` to `.env` and run `deploy-agent doctor` |
| The advisory model stays disabled although the four values are in the environment file | the environment file still carries `LLM_PROVIDER=disabled`, which switches the model off on purpose | remove that line or set it to `azure`, then run `deploy-agent model-check` |
| The portal names a model the operator did not choose | the provider comes from the environment file and from nowhere else | set `LLM_PROVIDER` in the environment file and restart the portal; the portal names the provider, it never changes it |
| The result of the deployment says that the deployment failed, with the reason in one line | the agent met a failure it did not expect | read the reason, fix what it names and run the deployment again; the attempt stays in the history with the same reason, and the full detail is in the log of the portal |
| The plan was refused and the reason is under the form | the agent could not read the repository, or the configuration is missing | read **What to do** in the card: it names the address, the branch or the credential to fix, and the raw output is behind **The detail** |
| The workload starts without the value that comes from the vault | the cluster carries no Key Vault CSI driver, or the workload has no identity to read the vault with | install the driver on the cluster and give the namespace a workload identity; the plan names the identity of every reference |
| The observation names a value of the vault that the driver did not sync | the secret does not exist in the vault, or the version of it does not, or the identity of the namespace may not read it | read the secret of the vault and the version of the reference, and the permission of the identity of the namespace |
| The observation names a value the secret of the operator does not carry | the secret was never created, or it was created before the value was declared | run the secret command again with the value in the file of the values |
| The terminal shows a stack trace and the portal shows nothing | the failure happened before the portal could answer | the failure is in the log of the portal, and the package of it is under the form that asked for the plan |
| The fields of the values stay empty although a file was chosen | the file holds no line of the form `KEY=value` | open the file: a line holds the name of a value, a sign and the value, and a line that starts with a hash is a comment |
| `project-list` is refused with 401 or 203 | the token is wrong, expired, or belongs to another organization | create a new token in the organization that `AZURE_DEVOPS_ORG` names, with the four scopes of the runbook |
| `project-list` is refused with 404 | the organization name does not match the address | the name is the part after `dev.azure.com/` in the browser address |
| `project-list` prints nothing | the organization has no project yet | create one with `deploy-agent project-create --name <project>` |
| The cloud path stops working after some weeks | the token expired, or an Entra backed organization made it inactive | create a new token, replace `AZURE_DEVOPS_PAT`, and sign in with it |
| The clone of a private repository is rejected | the token has expired or lacks the read scope | rotate the token and confirm the read:repository:bitbucket scope |
| Pipeline creation returns 400 | the definition is not in a repository the organization can read | publish the artifacts first, then create the pipeline |
| The build fails at the checkout step | the Bitbucket Cloud service connection is missing or expired | refresh the service connection |
| The build fails at the Docker task | the registry service connection cannot reach the registry | check the registry login and the image repository name |
| The deploy task reports a manifest error | the published manifests are out of date | republish and rerun the pipeline |
| The agent reports an image pull failure | the cluster cannot authenticate to the registry | create the image pull secret or attach the registry to the cluster |
| The apply step fails and the workload is unchanged | the manifests did not reach the cluster | read the error lines of the apply step, then the memory limit of the read back step: it shows what the cluster really holds |
| The apply step reports a resource as unchanged | the resource was already in the desired state | nothing to do, an unchanged resource is not a failure |
| The machine path refuses to deploy | no registry is configured | the machine pulls the image from a registry, so set `DEPLOY_AGENT_VM_REGISTRY` |
| The copy to the machine fails | the key or the account is refused | check `DEPLOY_AGENT_VM_IDENTITY_FILE` and `DEPLOY_AGENT_VM_USER`, and test the address with `ssh` |
| The container on the machine does not start | the image is not in the registry | run `docker pull` on the machine with the same reference |
| The remediation is refused | `DEPLOY_AGENT_DRY_RUN` is set | set it to false in the environment file and check `deploy-agent doctor` |
| The remediation prints the available actions instead of running | the identifier does not match an action | copy the identifier from the observation, or name the kind of the action, for example `increase_memory_limit` |
| The observation or the remediation refuses with "the plan of the job is not loaded" | the plan of the job is not in memory of the new process | pass `--plan` with the plan file the job was built from |
| The plan says the application is in a folder of the repository | the repository holds more than one application, and the agent deploys the one that serves a request | nothing to do; the other application is named in the findings of the plan |
| The pod never becomes ready and the log names a missing value | the application reads a value it did not receive | create the secret the findings of the plan name and fill in the keys they list; the values are in the environment file of the repository |
| The image carries the environment file of the repository | the `.dockerignore` of the plan was not published beside the container file | publish the artifacts again; the `.dockerignore` is one of them |
| The deployment refuses the plan | the plan was built for the other path | the plan command builds a cloud plan when `--target` is left out, so pass `--target local` or `--target cloud` |
| The pipeline is created and the build reports that the definition is missing | the artifacts were published but not pushed | commit and push the folder of the application in the workspace repository, then create the pipeline again |
| The push asks for a password | the credential is not in the environment | load the environment file with `set -a; . ./.env; set +a` before the push |
| The setup script reports that ngrok is not installed | the binary was never unpacked, or it was unpacked with `unzip` into a folder the account may not write to | unpack it into the home directory: `unzip -q /tmp/ngrok.zip -d "$HOME/.local/bin" && chmod +x "$HOME/.local/bin/ngrok"`, or with root: `sudo unzip -q /tmp/ngrok.zip -d /usr/local/bin` |
| The setup script reports that ngrok is installed but is not on the PATH | the binary is in the home directory and the shell does not look there | add it with `export PATH="$HOME/.local/bin:$PATH"` and put that line in the shell profile |
| The setup script reports that ngrok has no authtoken | no token was added | run `ngrok config add-authtoken <your token>`, or set `NGROK_AUTHTOKEN` in the environment |
| `deploy-agent public-url` reports that no tunnel is open | the tunnel was never started, or it was stopped | run `./scripts/setup_ngrok.sh` and read the address again |
| The public address does not answer | the tunnel of ngrok or the port forward of the agent is gone | both have to run: the deployment holds the port and `./scripts/setup_ngrok.sh` carries it |
| The browser shows the warning page of ngrok | the free plan asks for one click before it shows the application | click through once, or reserve a domain of the paid plan |
| A page on another site cannot call the application | the CORS list of the application does not carry the public origin | add the origin to the list of the application, and remember that the free plan changes the origin on every start |
| Every call of the portal is refused with 401 | the portal token is missing in the browser, or it does not match the value in the environment file | paste the value of `DEPLOY_AGENT_PORTAL_TOKEN` into the Portal token field of the header |
| The check of the repository is refused | the repository token is empty, expired, or it lacks the read scope | type the credential into the Repository token field of the form, or name the variable that holds it with `--token-env` |
