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

What the agent writes is Infrastructure as Code: the container file, the
pipeline and the manifests are generated, reviewed and committed like any
other code. They are the artefacts of a deployment, and they are read by a
reviewer before a pipeline is created.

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

## Workspace topology

The oumacavin Bitbucket Cloud workspace holds three repositories, each with one
owner. The developer owns the application, the platform team owns the artifact
repository, and the agent is mirrored next to them.

```mermaid
flowchart TB
    subgraph workspace["Bitbucket Cloud workspace oumacavin"]
        app["oumacavin/hello-world, the application, owned by the developer"]
        artifacts["oumacavin/deployment-workspace, generated Dockerfile, pipeline and manifests"]
        agentrepo["oumacavin/ai-deployment-agent, the agent, mirrored from GitHub"]
    end

    agent["Deployment agent"]
    platform["Platform team, owns the workspace repository and the allowlist"]
    developer["Developer, owns the application repository"]

    developer -->|"commits and requests deployments"| app
    developer -->|"requests a deployment"| agent
    agent -->|"reads the source"| app
    agent -->|"writes the generated artifacts"| artifacts
    agentrepo -.->|"the tooling that does it"| agent
    platform -->|"governs"| agent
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

## Bitbucket integration

Azure Pipelines learns about pushes through a webhook that Azure DevOps
registers in the Bitbucket repository, and it reads the source through a
Bitbucket Cloud service connection. That connection authenticates with OAuth
against a personal Bitbucket identity or with a username and password, which
is where an Atlassian API token fits.

```mermaid
sequenceDiagram
    actor Developer
    participant BB as Bitbucket Cloud
    participant ADO as Azure DevOps
    participant Pipeline as Pipeline run
    participant REG as Container registry
    participant K8S as Kubernetes cluster

    Developer->>BB: Push code to oumacavin/hello-world
    BB-->>ADO: Webhook reports the push
    ADO->>ADO: Queue the pipeline run
    Pipeline->>BB: Checkout the source with the Bitbucket Cloud service connection
    BB-->>Pipeline: Source tree
    Pipeline->>REG: Build and push the image
    Pipeline->>K8S: Apply the deployment, service and ingress manifests
    Pipeline-->>ADO: Build status and result
```

## Pipeline stages

```mermaid
flowchart LR
    subgraph workspace["Workspace repository checkout, one folder per application"]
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

## Service connection matrix

Three service connections carry the pipeline. Each one authorises exactly one
action, and the generated definition names them by role.

```mermaid
flowchart TB
    definition["azure-pipelines.yaml"]
    sc1["Bitbucket Cloud service connection, authorises the oumacavin workspace"]
    sc2["Docker Registry service connection, authorises the container registry"]
    sc3["Kubernetes service connection, authorises the cluster and namespace"]
    checkout["checkout of the application source"]
    build["Docker@2 login, build and push"]
    deploy["KubernetesManifest@1 apply"]

    definition -->|"source checkout uses"| sc1
    definition -->|"image push uses"| sc2
    definition -->|"manifest apply uses"| sc3
    sc1 --> checkout
    sc2 --> build
    sc3 --> deploy
```

## Credential flow

Every credential stays where its owner keeps it and reaches the system that
needs it through one narrow path. None of them is written into a generated
artifact, a commit or the audit log.

```mermaid
flowchart LR
    subgraph stores["Where the credential lives"]
        envfile[("Local environment file, ignored by git")]
        token["Atlassian API token, in the agent environment"]
        pat["Azure DevOps personal access token, in the agent environment"]
        registry["Registry credentials, in the Azure DevOps service connection"]
        kubeconfig["Cluster credentials, in the Azure DevOps service connection"]
    end

    agent["Deployment agent"]
    bitbucket[("Bitbucket Cloud")]
    pipeline["Azure Pipelines run"]
    cluster["Kubernetes cluster"]

    envfile -->|"loaded on start up, an exported value wins"| token
    token -->|"bearer header for REST, password for git"| agent
    pat -->|"basic header for REST"| agent
    agent -->|"clone and read the source"| bitbucket
    agent -->|"create pipeline, queue run, poll build"| pipeline
    registry -->|"pipeline logs in before the build"| pipeline
    kubeconfig -->|"pipeline applies the manifests"| pipeline
    pipeline -->|"push image and apply manifests"| cluster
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

## Failure surfaces

Three failure surfaces sit between the pipeline and the user, and each one
has a different owner. Only the third one reaches the agent diagnosis code.

```mermaid
flowchart TB
    run["Pipeline run"]
    build{"Image built and pushed?"}
    applied{"Manifests applied?"}
    healthy{"Workload healthy?"}

    build -->|"no, build failure"| buildfail["Build failure, no cluster change, fix the pipeline or the source"]
    build -->|"yes"| applied
    applied -->|"no, apply failure"| applyfail["Apply failure, the previous release still runs, fix the manifests or the credentials"]
    applied -->|"yes"| healthy
    healthy -->|"no, runtime failure"| runtimefail["Runtime failure, the workload is live but unhealthy, diagnose from logs"]
    healthy -->|"yes"| live["Live, the ingress serves the application"]

    runtimefail --> diagnosis["Collect pod state, events and the previous container log"]
    diagnosis --> proposal["Propose an allowlisted action"]
    proposal --> approval{"Approver recorded"}
    approval -->|"yes"| action["Apply the action and verify recovery"]
    approval -->|"no"| manual["Hand the finding to the developer"]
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

## API surface

```mermaid
flowchart LR
    subgraph interfaces["How the operator drives the agent"]
        portal["Web portal"]
        cli["Command line interface"]
    end

    subgraph http["HTTP endpoints"]
        health["GET /api/health"]
        plans["POST /api/plans"]
        publish["POST /api/plans/{id}/publish"]
        jobs["POST /api/jobs"]
        observe["POST /api/jobs/{id}/observe"]
        remediation["GET /api/jobs/{id}/remediation"]
        remediate["POST /api/jobs/{id}/remediate"]
    end

    subgraph commands["Command line commands"]
        plan["plan"]
        publishcmd["publish"]
        executecmd["execute"]
        observecmd["observe"]
        remediatecmd["remediate"]
        repocmd["repo-create"]
    end

    portal --> health
    portal --> plans
    portal --> jobs
    portal --> observe
    portal --> remediation
    portal --> remediate
    cli --> plan
    cli --> publishcmd
    cli --> executecmd
    cli --> observecmd
    cli --> remediatecmd
    cli --> repocmd
    plans --> publish
```

## Test strategy

```mermaid
flowchart TB
    unit["Unit tests, detection, generation, classification and redaction"]
    integration["Integration tests, mocked transports for Azure DevOps and Bitbucket"]
    contract["Contract checks, the pipeline payload, the service connection types and the branch listing"]
    live["Live environment, a kind cluster and a personal Azure DevOps project"]
    agentrepo["Agent repository, every meaningful change committed and pushed"]

    unit --> integration
    integration --> contract
    contract --> live
    live --> agentrepo
```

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
| Bitbucket integration | [bitbucket-integration.mmd](docs/diagrams/bitbucket-integration.mmd) |
| Repository resolution | [repository-resolution.mmd](docs/diagrams/repository-resolution.mmd) |
| Pipeline stages | [pipeline-stages.mmd](docs/diagrams/pipeline-stages.mmd) |
| Workspace topology | [workspace-topology.mmd](docs/diagrams/workspace-topology.mmd) |
| Artifact topology | [artifact-topology.mmd](docs/diagrams/artifact-topology.mmd) |
| Data flow | [data-flow.mmd](docs/diagrams/data-flow.mmd) |
| Kubernetes workload topology | [kubernetes-workload-topology.mmd](docs/diagrams/kubernetes-workload-topology.mmd) |
| Failure surfaces | [failure-surfaces.mmd](docs/diagrams/failure-surfaces.mmd) |
| Observability loop | [observability-loop.mmd](docs/diagrams/observability-loop.mmd) |
| Service connection matrix | [service-connection-matrix.mmd](docs/diagrams/service-connection-matrix.mmd) |
| Credential flow | [credential-flow.mmd](docs/diagrams/credential-flow.mmd) |
| Failure taxonomy | [failure-taxonomy.mmd](docs/diagrams/failure-taxonomy.mmd) |
| Security trust boundaries | [security-trust-boundaries.mmd](docs/diagrams/security-trust-boundaries.mmd) |
| API surface | [api-surface.mmd](docs/diagrams/api-surface.mmd) |
| Test strategy | [test-strategy.mmd](docs/diagrams/test-strategy.mmd) |
| Responsibility map | [responsibility-map.mmd](docs/diagrams/responsibility-map.mmd) |
| MVP roadmap | [mvp-roadmap.mmd](docs/diagrams/mvp-roadmap.mmd) |

Run `python3 scripts/validate_diagrams.py` to check that the files hold pure
Mermaid and that every link in the documentation resolves.

## Extension points

- A new stack means a new Dockerfile template and a detection rule.
- A detection rule names a file the repository carries. When no entry
  point is found, the stack carries no start command, the image says so
  and the plan carries a finding, rather than naming a file that the
  project does not have.
- A new target platform means a new integration that implements plan, execute,
  observe and remediate.
- A new remediation means an entry in the allowlist and a builder in the
  diagnosis module.
