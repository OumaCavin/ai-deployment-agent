# Requirements traceability

The sixteen requirements of the platform, and where each one is satisfied.
Every row names the module that carries the requirement and the test that
holds it in place.

| # | Requirement | Where it lives | Held by |
| --- | --- | --- | --- |
| 1 | Containerization, pipeline generation and cluster deployment without a DevOps team in the loop | `orchestrator.py`: `plan`, `publish`, `execute`, `local-deploy`, `deploy_to_vm` | `tests/test_orchestrator.py`, `tests/test_local.py`, `tests/test_vm_target.py` |
| 2 | Self-service deployments that remove the queue in front of a DevOps team | `api.py` and `portal/`: the portal carries the repository, the target and the approver | `tests/test_api.py`, `tests/test_dynamic_repositories.py` |
| 3 | The build requirements are decided from the code of the repository | `detection.py`: the framework, the runtime and the entry point are read from the manifest and the files | `tests/test_detection.py` |
| 4 | Bitbucket and GitHub are the source platforms | `integrations/bitbucket.py`, `integrations/github.py`, `repositories.py` | `tests/test_dynamic_repositories.py`, `tests/test_bitbucket.py` |
| 5 | The artifacts are deployment templates, container files and pipeline scripts | `generators/`: `dockerfile.py`, `kubernetes.py`, `pipeline.py`, `vm.py` | `tests/test_generators.py` |
| 6 | Kubernetes is the primary target, local or in the cloud | `local.py` for the kind cluster, `integrations/azure_devops.py` and `integrations/kubernetes.py` for the cloud | `tests/test_local.py`, `tests/test_two_paths.py` |
| 7 | A virtual machine is an alternative target | `vm.py`, `integrations/vm.py`, `generators/vm.py`, the `vm-deploy` command | `tests/test_vm_target.py` |
| 8 | The developer provides the repository, the target and the connection parameters | `models.py`: `DeploymentRequest`; the portal form and the command line | `tests/test_api.py`, `tests/test_cli.py` |
| 9 | The agent returns a live URL | `orchestrator.py`: `_live_url` for a cluster, `deploy_to_vm` for a machine | `tests/test_orchestrator.py`, `tests/test_vm_target.py` |
| 10 | The agent watches the logs, names the active problem and points at the error | `diagnosis.py`: `classify` and `extract_error_lines` | `tests/test_diagnosis.py`, `tests/test_local_loop.py` |
| 11 | The diagnosis reaches the developer and the fix is applied after the confirmation | `orchestrator.py`: `remediate` refuses without an approver and `security.py` holds the allowlist | `tests/test_apply_and_remediation.py`, `tests/test_security.py` |
| 12 | The step after the detection is the containerization | `orchestrator.py`: `plan` renders the container file directly after `detect_stack` | `tests/test_orchestrator.py` |
| 13 | The prototype is validated with a hello world application | `examples/` and the runbook, which deploys `oumacavin/hello-world` | `tests/test_local.py` |
| 14 | The first tool chain is Bitbucket into Azure DevOps into Kubernetes | The cloud path of `orchestrator.py` and `generators/pipeline.py` | `tests/test_azure_devops.py`, `tests/test_ado_client.py` |
| 15 | The portal is the interface, driven by the settings of the agent | `portal/` and `config.py`; the prompts of the advisory model are reviewed code | `tests/test_api.py` |
| 16 | The templates hold the deployment scripts, the security settings and the pipeline steps to the practices | `validation.py`: `check_pipeline`, `check_container_user`, `check_secrets`; `generators/` holds the reviewed templates | `tests/test_conformance.py` |

## How the practices are held

The requirement that the generated files follow the practices is not a
promise in a document. It is three checks that run over every artifact of
every plan, and their findings travel with the plan:

- `check_pipeline` reads the pipeline and reports a missing registry login, a
  build that runs before the login, a deploy stage that does not wait for the
  build, a checkout that keeps the credentials and the tag `latest`.
- `check_container_user` reports a container that runs as root or that names
  no account at all. Every generated image names the account it runs as.
- `check_secrets` reports a bearer token, a password or a connection string
  that reached a generated file.

A finding is a sentence a reviewer reads before the plan is approved, not an
error that appears in a build.

The checks run again when a deployment is verified. The command
`deploy-agent verify` builds the plan a second time from a fresh clone of
the repository, compares every artifact with the first one, compares the
committed files with the plan and asks the workload whether it answers, so
the operator does not have to compare the files by hand. The image tag is
left out of the comparison, because it carries the time of the plan and is
the identity of a deployment rather than a part of the result.

## The three targets

| Target | Command | Artifacts | What it changes |
| --- | --- | --- | --- |
| local | `deploy-agent local-deploy` | the container file and the manifests | the kind cluster of the machine |
| cloud | `deploy-agent execute` | the container file, the pipeline and the manifests | the cluster of the service connection |
| machine | `deploy-agent vm-deploy` | the container file and a compose file | the virtual machine |

Each target carries its own configuration and refuses a plan of another one.
The source of the application, the Bitbucket credentials, the advisory model
and the dry run switch are shared by the three.

## The requirements of the second review

A second review added sixteen requirements. Most of them were already
carried by the platform; the ones that were not are marked in the last
column.

| # | Requirement | Where it lives | What the review changed |
| --- | --- | --- | --- |
| 1 | Automate the pipeline, the containerization and the deployment | `orchestrator.py` | nothing |
| 2 | Read the source without manual parameters | `detection.py` | nothing |
| 3 | The developer provides the repository and the connection of the cluster | `models.py`, the portal | the kubeconfig and the context are now fields of the request, not only of the environment file |
| 4 | Generate the container files and the scripts of the language | `generators/dockerfile.py`, `generators/vm.py` | nothing |
| 5 | Produce pipeline templates, build definitions, deployment scripts and manifests | `generators/` | nothing |
| 6 | Kubernetes is the primary target | `local.py`, `integrations/kubernetes.py` | nothing |
| 7 | The portal removes the queue in front of the DevOps team | `portal/` | nothing |
| 8 | The detection decides the dependencies, the base image and the runtime flags | `detection.py` | the base image now carries the version the project declares, for every language |
| 9 | The generation of the files is automated Infrastructure as Code | `docs/ARCHITECTURE.md` | the term is named and the artefacts are described as the code they are |
| 10 | The generated configurations meet the requirements of the platform | `validation.py` | nothing |
| 11 | The connection of the cluster carries the credentials and the endpoints | `models.py`, `integrations/vm.py` | the connection is a request field, and the machine path states what it carries |
| 12 | The log analysis correlates the stack traces with the code and proposes the change | `diagnosis.py`, `orchestrator.py` | the observation now reads the code around the place the logs name, and the advisory step names the change |
| 13 | The portal carries the prompts, the connection parameters and the state | `portal/`, `prompts.py` | the portal shows the predefined prompts of the agent |
| 14 | Azure DevOps executes the build and releases the image | `generators/pipeline.py` | nothing |
| 15 | The self-service removes the repetitive provisioning | `docs/RUNBOOK.md` | nothing |
| 16 | The inspection reads a large log set without manual filtering | `orchestrator.py` | the observation reads five hundred lines by default, and the amount is a parameter |
| 17 | After the container files, the build definitions reach the engine | `orchestrator.py`: `publish` and `execute` | nothing |
| 18 | A runtime fix waits for a confirmation | `orchestrator.py`: `remediate` | nothing |
| 19 | Without guidance the agent follows the standard practices | `generators/` | nothing |
| 20 | The agent generates its own infrastructure for distinct estates | `orchestrator.py` | nothing |
| 21 | Between the detection and the deployment the image is built and pushed | `generators/pipeline.py` | nothing |
| 22 | The build tools are decided from the extensions, the manifests and the syntax | `detection.py` | nothing |
| 23 | The observability isolates the errors and proposes the update that resolves the downtime | `orchestrator.py`, `prompts.py` | the origin of the failure is named, with the code around it |

## The origin of a failure

The observation of a workload does more than count the restarts. The logs of
a failing container carry the place the failure starts:

```text
Traceback (most recent call last):
  File "/app/main.py", line 42, in handler
    raise ValueError("boom")
ValueError: boom
```

The agent reads that place, looks for the file in the source of the
application and attaches the code around it to the finding:

```text
main.py:42
   40 def handler(request):
   41     payload = read(request)
   42     raise ValueError("boom")
   43 def other():
```

The advisory step receives that code and names the change that would fix
the failure. It still never edits the source of the application: the agent
proposes, and a person applies.

