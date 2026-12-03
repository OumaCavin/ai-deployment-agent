# Architecture

## System context

The agent sits between a developer and the delivery platform. It reads the
application source, writes the infrastructure files, drives Azure DevOps and
reports the outcome.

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

```mermaid
flowchart TB
    subgraph l1["Layer 1, intake"]
        int["Portal and CLI, repository, branch, target, credentials"]
    end
    subgraph l2["Layer 2, analysis and generation"]
        det["Stack detection with evidence"]
        gen["Dockerfile, pipeline and manifest generation"]
    end
    subgraph l3["Layer 3, execution"]
        ado["Azure DevOps pipeline creation, run and build polling"]
        k8s["Kubernetes apply, status, events and logs"]
    end
    subgraph l4["Layer 4, diagnosis and governance"]
        dia["Classification, proposed fix, approval, applied fix"]
        gov["Audit log and secret redaction"]
    end

    l1 --> l2
    l2 --> l3
    l3 --> l4
    l4 -->|"live URL and findings"| l1
    gov -.->|"cross cutting control"| l2
    gov -.-> l3
```

## Agent architecture

```mermaid
flowchart TB
    subgraph interfaces["Interfaces"]
        portal["Web portal"]
        cli["Command line interface"]
    end

    subgraph orchestration["Orchestration"]
        orch["Deployment orchestrator state machine"]
        jobs["Job and plan store"]
    end

    subgraph analysis["Analysis"]
        detect["Stack detector with recorded evidence"]
        diag["Failure diagnosis and classification"]
    end

    subgraph generation["Generation from reviewed templates"]
        docker["Dockerfile generator"]
        pipeline["Pipeline generator"]
        manifests["Manifest generator"]
    end

    subgraph adapters["External system adapters"]
        bitbucket["Bitbucket adapter"]
        adoclient["Azure DevOps adapter"]
        kube["Kubernetes adapter"]
        model["Language model adapter, advisory only"]
    end

    subgraph governance["Governance"]
        policy["Approval gates and remediation allowlist"]
        audit["Append only audit log"]
        redaction["Secret redaction"]
    end

    portal --> orch
    cli --> orch
    orch --> jobs
    orch --> detect
    orch --> generation
    orch --> adapters
    orch --> diag
    diag --> model
    diag --> kube
    orch --> governance
    policy --> audit
    redaction --> policy
```

## Job state machine

```mermaid
stateDiagram-v2
    [*] --> Planned
    Planned --> Approved : approver recorded on the job
    Approved --> PipelineCreated : pipeline created
    PipelineCreated --> Running : run queued
    Running --> Deployed : build succeeded and manifests applied
    Running --> Failed : build failed
    Failed --> Observed : cluster signals collected
    Observed --> Deployed : workload healthy
    Observed --> RemediationProposed : finding with allowlisted action
    RemediationProposed --> RemediationApproved : approver recorded
    RemediationApproved --> Remediated : action applied
    Remediated --> Observed : verify recovery
    Deployed --> [*]
```

Two transitions require an approver: the transition from planned to approved,
and the transition from remediation_proposed to remediation_approved. The
approver identity is recorded on the job and in the audit log.

## Artifact topology

The application source stays where the developers keep it, in the oumacavin
Bitbucket Cloud workspace. The generated artifacts live in a deployment
workspace repository that the platform team owns. That repository may sit in
Azure Repos, which is the default, or in the same Bitbucket workspace when the
pipeline is given a Bitbucket Cloud service connection and a workspace
repository type of bitbucket.

```mermaid
flowchart TB
    subgraph teamapp["oumacavin/app, application repository, read only for the agent"]
        appfiles["Source code and build manifests"]
    end

    subgraph workspace["oumacavin/deployment-workspace, artifact repository, owned by the platform team"]
        pipe["azure-pipelines.yaml"]
        dockerfile["Dockerfile"]
        k8sdir["k8s deployment.yaml, service.yaml, ingress.yaml"]
    end

    agent["Deployment agent"]
    registry[("Container registry")]
    cluster["Kubernetes namespace"]

    agent -->|"reads the source tree"| appfiles
    agent -->|"writes generated artifacts"| workspace
    workspace -->|"image pushed by the pipeline"| registry
    workspace -->|"manifests applied by the pipeline"| cluster
```

## Deployment sequence

```mermaid
sequenceDiagram
    actor Developer
    participant Portal as Portal and CLI
    participant Agent as Deployment agent
    participant BB as Bitbucket Cloud
    participant ADO as Azure DevOps
    participant REG as Container registry
    participant K8s as Kubernetes cluster

    Developer->>Portal: Repository, branch, service, namespace, target
    Portal->>Agent: Build plan
    Agent->>BB: Download branch snapshot
    BB-->>Agent: Source tree
    Agent->>Agent: Detect stack, render Dockerfile, pipeline and manifests
    Agent-->>Portal: Plan with evidence and validation findings
    Developer->>Portal: Approve execution
    Portal->>Agent: Execute with approver identity
    Agent->>ADO: Create pipeline with YAML configuration path and repository
    ADO-->>Agent: Pipeline identifier
    Agent->>ADO: Queue pipeline run
    ADO-->>Agent: Run identifier
    loop Until the build completes
        Agent->>ADO: Read build status
        ADO-->>Agent: Status and result
    end
    ADO->>REG: Build and push image with immutable tag
    ADO->>K8s: Apply deployment, service and ingress manifests
    Agent->>K8s: Read pod state, events and current and previous logs
    K8s-->>Agent: Cluster signals
    Agent-->>Portal: Live URL and findings
    Portal-->>Developer: Deployment outcome
```

## Pipeline stages

```mermaid
flowchart LR
    subgraph workspace["Workspace repository checkout"]
        wsfiles["azure-pipelines.yaml, Dockerfile, k8s manifests"]
    end

    subgraph source["Application source checkout"]
        srcfiles["Bitbucket repository through a service connection"]
    end

    subgraph build["Stage Build"]
        stage["Copy source next to the generated Dockerfile"]
        login["Docker@2 login to the registry service connection"]
        push["Docker@2 build and push with an immutable tag"]
    end

    subgraph deploy["Stage Deploy"]
        apply["KubernetesManifest@1 apply the manifests"]
        verify["Rollout verification and live URL read by the agent"]
    end

    wsfiles --> stage
    srcfiles --> stage
    stage --> login
    login --> push
    push --> apply
    apply --> verify
```

## Failure taxonomy

```mermaid
flowchart TD
    signals["Signals: pod phase, last terminated reason, exit code, events, logs"]
    signals --> oom{"Exit code 137 or reason OOMKilled?"}
    oom -->|"yes"| oomfind["out_of_memory"]
    oom -->|"no"| pull{"Image pull error in the events?"}
    pull -->|"yes"| pullfind["image_pull_failure"]
    pull -->|"no"| crash{"CrashLoopBackOff or repeated restarts with exit code 1?"}
    crash -->|"yes"| crashfind["container_crash"]
    crash -->|"no"| warnfind["cluster_warning"]

    oomfind --> oomact["Increase memory limit, scale replicas"]
    pullfind --> pullact["Recreate pull secret, roll back"]
    crashfind --> crashact["Roll back, restart rollout"]
    warnfind --> warnact["Restart rollout"]
```

## Observability loop

```mermaid
flowchart LR
    deploy["Deployment applied"]
    monitor["Monitor pod state, events and logs"]
    detect["Detect issue and classify signature"]
    root["Cross reference logs and the deployment revision"]
    propose["Propose an allowlisted fix"]
    gate{"Approver recorded"}
    execute["Execute the fix"]
    verify["Verify recovery"]
    close["Deployment stable"]

    deploy --> monitor
    monitor --> detect
    detect --> root
    root --> propose
    propose --> gate
    gate -->|"approved"| execute
    gate -->|"rejected"| close
    execute --> verify
    verify --> close
    verify -->|"still unhealthy"| monitor
```

## Security model

```mermaid
flowchart TB
    subgraph untrusted["Untrusted input zone"]
        repo["Repository content, configuration files, pull request text"]
    end

    subgraph operator["Operator controlled zone"]
        portal["Portal inputs and approver identity"]
        params["Target cluster, namespace, image, service connections"]
    end

    subgraph secretzone["Secret zone"]
        creds["Service connection credentials and personal access token"]
    end

    subgraph core["Agent core"]
        deterministic["Detector and generators, deterministic"]
        advisory["Advisory model step, explanation only"]
    end

    subgraph controls["Controls"]
        gate["Approval gates"]
        allow["Remediation allowlist"]
        audit["Audit log and secret redaction"]
    end

    repo -->|"read as data, never as instructions"| deterministic
    portal --> gate
    params --> gate
    creds -->|"never logged and never embedded in artifacts"| gate
    deterministic --> advisory
    advisory -->|"proposal only, never a decision"| gate
    gate --> allow
    allow --> audit
```

The four rules behind that picture: credentials never reach an artifact or a
log line, repository content is data rather than instructions, the agent
writes only to the workspace repository, and every state change carries an
approver and an audit entry.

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

## Diagram index

Every diagram is stored as raw Mermaid in `docs/diagrams`, so GitHub renders
the file directly. The same sources are embedded above as fenced blocks.

| Diagram | File |
| --- | --- |
| System context | [system-context.mmd](docs/diagrams/system-context.mmd) |
| Layered view | [layered-view.mmd](docs/diagrams/layered-view.mmd) |
| Container architecture | [container-architecture.mmd](docs/diagrams/container-architecture.mmd) |
| Deployment sequence | [deployment-sequence.mmd](docs/diagrams/deployment-sequence.mmd) |
| Job state machine | [job-state-machine.mmd](docs/diagrams/job-state-machine.mmd) |
| Pipeline stages | [pipeline-stages.mmd](docs/diagrams/pipeline-stages.mmd) |
| Artifact topology | [artifact-topology.mmd](docs/diagrams/artifact-topology.mmd) |
| Data flow | [data-flow.mmd](docs/diagrams/data-flow.mmd) |
| Kubernetes workload topology | [kubernetes-workload-topology.mmd](docs/diagrams/kubernetes-workload-topology.mmd) |
| Observability loop | [observability-loop.mmd](docs/diagrams/observability-loop.mmd) |
| Failure taxonomy | [failure-taxonomy.mmd](docs/diagrams/failure-taxonomy.mmd) |
| Security trust boundaries | [security-trust-boundaries.mmd](docs/diagrams/security-trust-boundaries.mmd) |
| Responsibility map | [responsibility-map.mmd](docs/diagrams/responsibility-map.mmd) |
| MVP roadmap | [mvp-roadmap.mmd](docs/diagrams/mvp-roadmap.mmd) |

Run `python3 scripts/validate_diagrams.py` to check that the files hold pure
Mermaid and that every link in the documentation resolves.

## Extension points

- A new stack means a new Dockerfile template and a detection rule.
- A new target platform means a new integration that implements plan, execute,
  observe and remediate.
- A new remediation means an entry in the allowlist and a builder in the
  diagnosis module.
