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
        machinecompose["Compose and deployment script generator"]
    end

    subgraph adapters["External system adapters"]
        bitbucket["Bitbucket adapter"]
        adoclient["Azure DevOps adapter"]
        kube["Kubernetes adapter"]
        ssh["Virtual machine adapter over SSH"]
        model["Language model adapter, advisory only"]
    end

    subgraph governance["Governance"]
        policy["Approval gates and remediation allowlist"]
        audit["Append only audit log"]
        redaction["Secret redaction"]
        conformance["Conformance checks over every generated artifact"]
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
    conformance --> policy
```

## The deployment paths

The agent deploys in three ways, and each way carries its own
configuration. A plan belongs to the path it was built for, and every
command refuses a plan of another path.

```mermaid
flowchart TB
    request["Deployment request: repository, service, target"]
    plan["Plan, carries the target it was built for"]
    refuse["A command refuses a plan of another path and names the flag that builds the right one"]

    plan -->|"--target local"| localcmd
    plan -->|"--target cloud"| cloudcmd
    plan -->|"--target vm"| machinecmd
    plan -.-> refuse

    subgraph local["The local path, DEPLOY_AGENT_LOCAL_*"]
        localcmd["deploy-agent local-deploy"]
        localregistry[("Registry on this machine")]
        localtarget[("kind cluster on this machine")]
    end

    subgraph cloud["The cloud path, AZURE_DEVOPS_* and DEPLOY_AGENT_CLOUD_*"]
        cloudcmd["deploy-agent execute"]
        cloudpipeline["Azure DevOps pipeline, created under an approval"]
        cloudregistry[("Registry of the service connection")]
        cloudtarget[("Cluster of the cloud")]
    end

    subgraph machine["The machine path, DEPLOY_AGENT_VM_*"]
        machinecmd["deploy-agent vm-deploy"]
        machineregistry[("Registry the machine pulls from")]
        machinetarget[("Virtual machine over SSH")]
    end

    localcmd -->|"builds, pushes and applies"| localtarget
    localcmd --> localregistry
    cloudcmd -->|"creates and queues"| cloudpipeline
    cloudpipeline -->|"builds and pushes"| cloudregistry
    cloudpipeline -->|"applies the manifests"| cloudtarget
    machinecmd -->|"pushes the image"| machineregistry
    machinecmd -->|"copies the compose file and starts the container"| machinetarget
```

## The local path

The local path needs no cloud account. It builds the image on the machine
of the operator, pushes it to a registry on the same machine and applies
the manifests to a kind cluster, so the whole loop can be validated on a
laptop.

```mermaid
flowchart LR
    source["Cloned source and the generated container file"]
    build["1. build the image, immutable tag"]
    push["2. push the image"]
    registry[("Registry on localhost:5000")]
    namespace["3. create the namespace"]
    apply["4. apply the manifests"]
    readback["5. read back the memory limit the cluster holds"]
    rollout["6. wait for the rollout"]
    cluster[("kind cluster")]
    endpoint["Endpoint, port forward to http://localhost:8080"]
    loaded["Without a registry the image is loaded into the nodes instead of pushed"]

    source --> build
    build --> push
    push --> registry
    registry -->|"pulled under the same name through the containerd mirror"| cluster
    build --> namespace
    namespace --> apply
    apply --> readback
    readback --> rollout
    rollout --> cluster
    cluster --> endpoint
    push -.-> loaded
    loaded -.-> cluster
```

## The machine path

The machine path runs the container on a virtual machine. The agent builds
the image, pushes it to a registry the machine can pull from, copies the
compose file and the deployment script over SSH and starts the container
there.

```mermaid
flowchart LR
    subgraph here["On the machine of the operator"]
        agent["Deployment agent"]
        build["1. build the image"]
        push["2. push the image to the registry"]
        registry[("Registry the machine pulls from")]
    end

    subgraph there["On the target machine, reached over SSH"]
        mkdir["3. create the directory"]
        compose["4. copy the compose file"]
        script["5. copy the deployment script"]
        start["6. start the container"]
        state["7. read the state of the container"]
        container[("Container, the compose service")]
    end

    agent --> build
    build --> push
    push --> registry
    agent --> mkdir
    mkdir --> compose
    compose --> script
    script --> start
    start --> container
    container --> state
    registry -->|"pulled by the container"| container
    container --> url["Live URL, http://host:port"]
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

## The deployment history

```mermaid
flowchart LR
    subgraph agent["The agent"]
        plan["Plan, the artifacts of one deployment"]
        job["Job, one run of the plan"]
        observe["Observation, the findings of the workload"]
        change["Remediation, one approved change"]
    end

    ledger["Deployment ledger, one append-only line per change"]
    page["Portal, the deployments and the issues"]
    command["Command line, deployments and deployment-show"]

    plan --> job
    job --> ledger
    observe --> ledger
    change --> ledger
    ledger --> page
    ledger --> command
```

Every deployment is written to the ledger when it changes, so the history
survives the process that ran it. The ledger is an append-only file with
one line per change, and the line holds the state of the workload and the
inputs of the plan. It holds no value of the application and no
credential, so it can be shown in a browser.

The record is written when the job is created, when the build completes,
when the workload is observed and when a remediation is applied. The
history keeps the last state of each deployment, and the findings of the
deployments of a service are grouped, so a finding that repeats is a
problem of the service and not of one run.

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
        subgraph folder["A folder per application, named after the service"]
            pipe["azure-pipelines.yaml"]
            dockerfile["Dockerfile"]
            k8sdir["k8s deployment.yaml, service.yaml, ingress.yaml"]
        end
        other["A folder of another application, the definitions never collide"]
    end

    agent["Deployment agent"]
    registry[("Container registry")]
    cluster["Kubernetes namespace"]

    agent -->|"reads the source tree"| appfiles
    agent -->|"writes the generated artifacts"| folder
    folder -->|"image pushed by the pipeline"| registry
    folder -->|"manifests applied by the pipeline"| cluster
    other -.->|"the pipeline is created against the folder of its application"| folder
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

The portal adds two credentials of its own, and they sit on two different
sides of the process. The portal token guards the API of the agent: it is
the credential of the browser, every call carries it as a bearer header,
and it is optional, because a portal that listens on the loopback
interface needs none. The repository token guards the source: it travels
with the request that checks the repository and with the clone, it
reaches git through an askpass helper, and it is never written into a
plan, a job record, the ledger or the audit log.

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

## Configuration precedence

The agent reads its configuration from the process environment, from the
local environment file and from an Azure App Configuration store. A value
that is already in the shell wins over the file, and the file wins over the
store.

```mermaid
flowchart TB
    shell["The shell, an exported value"]
    envfile[("The environment file, .env next to the command")]
    store[("Azure App Configuration, read once at start up")]
    load["The agent loads its settings from the environment"]
    understood["Only the variables the agent understands are taken"]
    doctor["The report says what was found and what is missing"]

    subgraph settings["The settings of the agent"]
        local["Local path settings, DEPLOY_AGENT_LOCAL_*"]
        cloud["Cloud path settings, AZURE_DEVOPS_* and DEPLOY_AGENT_CLOUD_*"]
        machine["Machine path settings, DEPLOY_AGENT_VM_*"]
        shared["Shared settings: the source credential, the advisory model, the dry run switch"]
    end

    shell -->|"highest priority"| load
    envfile -->|"middle priority"| load
    store -->|"lowest priority"| load
    load --> understood
    understood --> local
    understood --> cloud
    understood --> machine
    understood --> shared
    load --> doctor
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

## The origin of a failure

The logs of a failing container name the place the failure starts. The
agent reads that place in the source of the application and attaches the
code around it to the finding.

```mermaid
flowchart LR
    logs["Container logs of the failing pod, current and previous"]
    classify["Classify the failure, for example out_of_memory"]
    trace["Read the place the trace names, main.py:42"]
    source["Read the source of the application again"]
    section["Attach the code around the place that failed"]
    finding["Finding with the code origin"]
    advisory["Advisory model step, names the change that would fix it"]
    proposal["An allowlisted action is proposed"]
    gate{"Approver recorded"}
    applied["The action is applied to the cluster"]
    manual["A person applies the change to the source of the application"]

    logs --> classify
    classify --> trace
    trace --> source
    source --> section
    section --> finding
    finding --> advisory
    advisory --> proposal
    proposal --> gate
    gate -->|"approved"| applied
    gate -->|"rejected"| manual
    finding -.->|"the agent never edits the source"| manual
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

## Conformance checks

The generated files are checked against the practices of the platform
before they are published. A finding is a sentence a reviewer reads, not an
error that appears in a build.

```mermaid
flowchart LR
    artifacts["Generated artifacts: Dockerfile, pipeline and manifests"]
    dockercheck["check_dockerfile, every instruction is understood by the builder"]
    usercheck["check_container_user, the image names the account it runs as"]
    pipelinecheck["check_pipeline, login before the build, the deploy waits for the build, no kept credentials, no latest tag"]
    secretscheck["check_secrets, no bearer token, password or connection string"]
    kindcheck["The manifests parse as YAML and declare a Kubernetes kind"]
    findings["Findings on the plan, sentences a reviewer reads"]
    gate{"A reviewer approves the plan"}
    publish["The artifacts are published and committed"]
    template["The template is corrected and the plan is built again"]

    artifacts --> dockercheck
    artifacts --> usercheck
    artifacts --> pipelinecheck
    artifacts --> secretscheck
    artifacts --> kindcheck
    dockercheck --> findings
    usercheck --> findings
    pipelinecheck --> findings
    secretscheck --> findings
    kindcheck --> findings
    findings --> gate
    gate -->|"approved"| publish
    gate -->|"not approved"| template
    template --> artifacts
```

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
        prompts["GET /api/prompts"]
        repositories["POST /api/repositories/validate"]
        plans["POST /api/plans"]
        publish["POST /api/plans/{id}/publish"]
        jobs["POST /api/jobs"]
        job["GET /api/jobs/{id}"]
        observe["POST /api/jobs/{id}/observe"]
        remediation["GET /api/jobs/{id}/remediation"]
        remediate["POST /api/jobs/{id}/remediate"]
        deployments["GET /api/deployments"]
        deployment["GET /api/deployments/{id}"]
        services["GET /api/services"]
        environment["POST /api/plans/{id}/environment"]
    end

    subgraph commands["Command line commands"]
        plan["plan"]
        publishcmd["publish"]
        executecmd["execute"]
        localcmd["local-deploy"]
        machinecmd["vm-deploy"]
        observecmd["observe"]
        remediatecmd["remediate"]
        verifycmd["verify"]
        validatecmd["validate-repo"]
        repocmd["repo-create"]
        clonecmd["repo-clone"]
        projectcmd["project-list, project-create"]
        connectioncmd["service-connection-create, service-connection-list, service-connection-types"]
        doctorcmd["doctor"]
        servecmd["serve"]
        deploymentscmd["deployments"]
        deploymentcmd["deployment-show"]
        environmentcmd["environment"]
    end

    portal --> health
    portal --> prompts
    portal --> repositories
    portal --> plans
    portal --> jobs
    portal --> job
    portal --> observe
    portal --> remediation
    portal --> remediate
    portal --> deployments
    portal --> deployment
    portal --> services
    portal --> environment
    cli --> plan
    cli --> publishcmd
    cli --> executecmd
    cli --> localcmd
    cli --> machinecmd
    cli --> observecmd
    cli --> remediatecmd
    cli --> verifycmd
    cli --> validatecmd
    cli --> repocmd
    cli --> clonecmd
    cli --> projectcmd
    cli --> connectioncmd
    cli --> doctorcmd
    cli --> servecmd
    cli --> deploymentscmd
    cli --> deploymentcmd
    cli --> environmentcmd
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

## Continuous delivery

The agent delivers itself with the same pipeline shape it writes for the
applications it deploys. The verification runs first, the image is built from
the container file of the repository, and the cluster is only changed after
an approver accepted the run.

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

The two pipelines have different jobs and different owners. The integration
pipeline on GitHub Actions answers the question "is this change safe to
merge", and it runs the tests, the repository rules, the diagram validation
and the build of the image. The delivery pipeline on Azure DevOps answers
the question "is this release allowed to reach the cluster", and it runs
against the service connections of the organization.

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

The image runs the portal. The health endpoint answers at `/api/health`,
and the probes of the manifest use it. The credentials of the integrations
are read from an optional secret, so the pod starts even when the secret was
never created, and the agent reports which connection is missing.

## The source layout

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

## The workspace artifacts

Every application of the workspace repository has a folder of its own, and
the folder holds the artifacts the agent generated for it.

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

## Diagram index

Every diagram is stored as raw Mermaid in `docs/diagrams`, so GitHub renders
the file directly. The same sources are embedded above as fenced blocks.

| Diagram | File |
| --- | --- |
| System context | [system-context.mmd](docs/diagrams/system-context.mmd) |
| The deployment paths | [deployment-paths.mmd](docs/diagrams/deployment-paths.mmd) |
| The local path | [local-path.mmd](docs/diagrams/local-path.mmd) |
| The machine path | [machine-path.mmd](docs/diagrams/machine-path.mmd) |
| Configuration precedence | [configuration-precedence.mmd](docs/diagrams/configuration-precedence.mmd) |
| The origin of a failure | [failure-origin.mmd](docs/diagrams/failure-origin.mmd) |
| Conformance checks | [conformance-checks.mmd](docs/diagrams/conformance-checks.mmd) |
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
| The two tokens of the portal | [portal-credentials.mmd](docs/diagrams/portal-credentials.mmd) |
| Failure taxonomy | [failure-taxonomy.mmd](docs/diagrams/failure-taxonomy.mmd) |
| Security trust boundaries | [security-trust-boundaries.mmd](docs/diagrams/security-trust-boundaries.mmd) |
| API surface | [api-surface.mmd](docs/diagrams/api-surface.mmd) |
| The deployment history | [deployment-history.mmd](docs/diagrams/deployment-history.mmd) |
| Test strategy | [test-strategy.mmd](docs/diagrams/test-strategy.mmd) |
| Responsibility map | [responsibility-map.mmd](docs/diagrams/responsibility-map.mmd) |
| MVP roadmap | [mvp-roadmap.mmd](docs/diagrams/mvp-roadmap.mmd) |
| Continuous delivery | [ci-cd-pipeline.mmd](docs/diagrams/ci-cd-pipeline.mmd) |
| The delivery topology | [delivery-topology.mmd](docs/diagrams/delivery-topology.mmd) |
| The source layout | [source-layout.mmd](docs/diagrams/source-layout.mmd) |
| The workspace artifacts | [workspace-artifacts.mmd](docs/diagrams/workspace-artifacts.mmd) |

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
