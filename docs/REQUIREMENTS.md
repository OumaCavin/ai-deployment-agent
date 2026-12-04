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

## The three targets

| Target | Command | Artifacts | What it changes |
| --- | --- | --- | --- |
| local | `deploy-agent local-deploy` | the container file and the manifests | the kind cluster of the machine |
| cloud | `deploy-agent execute` | the container file, the pipeline and the manifests | the cluster of the service connection |
| machine | `deploy-agent vm-deploy` | the container file and a compose file | the virtual machine |

Each target carries its own configuration and refuses a plan of another one.
The source of the application, the Bitbucket credentials, the advisory model
and the dry run switch are shared by the three.
