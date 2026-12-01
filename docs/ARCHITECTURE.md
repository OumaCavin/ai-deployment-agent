# Architecture

## Layers

| Layer | Component | Responsibility |
| --- | --- | --- |
| Intake | portal and CLI | collect the repository, the target and the credentials |
| Analysis | detection | decide the stack and record the evidence for the decision |
| Generation | generators | render the Dockerfile, the pipeline and the manifests |
| Execution | integrations | drive Azure DevOps, Bitbucket and Kubernetes |
| Diagnosis | diagnosis | classify failures from pod state, events and logs |
| Governance | security and audit | enforce approvals, redact secrets, record every action |

The orchestrator owns the state machine. Every other component is a step with
one input and one output, which keeps the flow reviewable and testable.

## Job state machine

```text
planned -> approved -> pipeline_created -> running -> deployed
                                              |
                                              v
                                           failed -> observed -> remediation_proposed
                                                                      |
                                                                      v
                                                          remediation_approved -> remediated
```

Two transitions require an approver: the transition from planned to approved,
and the transition from remediation_proposed to remediation_approved. The
approver identity is recorded on the job and in the audit log.

## Artifact topology

The application source stays where the developers keep it. The generated
artifacts live in a workspace repository that the platform team owns:

```text
team/deployment-workspace
  azure-pipelines.yaml     pipeline definition
  Dockerfile               container image definition
  k8s/deployment.yaml      workload
  k8s/service.yaml         in-cluster address
  k8s/ingress.yaml         public entry point
```

The pipeline checks out both repositories: the workspace repository as self,
and the application repository as the source resource. The source content is
staged next to the generated Dockerfile before the image is built.

## API contract

| Operation | Method and route | Notes |
| --- | --- | --- |
| Create pipeline | POST /{org}/{project}/_apis/pipelines?api-version=7.1 | configuration.path must point at a YAML file inside a repository |
| Run pipeline | POST /{org}/{project}/_apis/pipelines/{id}/runs?api-version=7.1 | scope vso.build_execute |
| Read build | GET /{org}/{project}/_apis/build/{id}?api-version=7.1 | status and result polling |
| Service endpoint types | GET /{org}/_apis/serviceendpoint/types?api-version=7.1 | scope vso.serviceendpoint |
| Create service connection | POST /{org}/{project}/_apis/serviceendpoint/endpoints?api-version=7.1 | endpoint body carries type, url and authentication |

Repository resources in the pipeline definition support the types git, github,
githubenterprise and bitbucket. A Bitbucket Cloud repository requires a
Bitbucket Cloud service connection for authorization.

## Failure taxonomy

| Signature | Detection signal | Proposed actions |
| --- | --- | --- |
| out_of_memory | last terminated reason OOMKilled, exit code 137 | increase memory limit, scale replicas |
| image_pull_failure | event text about a failed or denied pull | recreate pull secret, roll back |
| container_crash | CrashLoopBackOff event or repeated restarts with exit code 1 | roll back, restart rollout |
| cluster_warning | warning events without a matching signature | restart rollout |

Classification is rule based. The model step may add a short explanation of
the logs to a finding, and it cannot change the signature or the actions.

## Security model

- Credentials arrive through the environment or through Azure DevOps service
  connections. They are never written into a generated file or into the audit
  log, and the log helper redacts known secret values.
- Repository content is untrusted input. It reaches the model inside a marked
  data block, it is truncated before it is sent, and it cannot influence the
  target cluster, the namespace, the service connections or the pipeline
  definition.
- The agent writes only to the workspace repository. Application repositories
  stay read only.
- Remediation actions come from a fixed allowlist. Anything that would change
  application source is proposed as a reviewable patch instead of an executed
  command.
- The audit log is append only and records plans, approvals, build outcomes,
  observations and applied remediations.

## Extension points

- A new stack means a new Dockerfile template and a detection rule.
- A new target platform means a new integration that implements plan, execute,
  observe and remediate.
- A new remediation means an entry in the allowlist and a builder in the
  diagnosis module.
