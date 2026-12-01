# MVP scope

## Phase 1 scope

In scope:

- A portal and a command line interface that accept a repository, a branch, a
  service name, a namespace, an image repository and a public host.
- Deterministic stack detection for .NET, Node, Python, Java and Go, with the
  evidence for each decision recorded in the plan.
- Dockerfile, pipeline and manifest generation from reviewed templates.
- An Azure DevOps adapter that creates a pipeline, runs it and polls the build.
- A Kubernetes adapter that applies manifests, reads pod state, reads events,
  reads current and previous container logs, and resolves the ingress host.
- An approval gate in front of pipeline creation and in front of every
  remediation, with an append-only audit trail.
- A dry-run planning mode that produces the whole artifact set without calling
  a cloud API.

Out of scope for Phase 1:

- Virtual machine targets and multi-cluster management.
- Generating pull requests that patch application source.
- Backends for metric and trace storage.
- Multi-tenant identity, billing and quota management.
- Automatic creation of the Azure DevOps project, service connections and
  container registry, which remain a platform setup task.

## Acceptance criteria

1. A plan is produced from a repository reference in one command, with no
   cloud API call, and it names the detected stack and its evidence.
2. The published workspace contains a Dockerfile, a pipeline definition and
   three manifests, and every file parses as the format it claims.
3. The pipeline definition declares the Bitbucket repository resource, the
   Docker build and push task, and the Kubernetes manifest task.
4. Creating a pipeline sends a YAML configuration that points at the published
   definition, and running it returns a run identifier that can be polled.
5. Observing a workload that was terminated with exit code 137 produces a
   finding with the out_of_memory signature and at least one allowlisted
   action.
6. A remediation without an approver is refused, and a remediation with an
   approver writes an entry to the audit log.

## Phase 2 scope

Phase 2 adds the closed loop: continuous log monitoring, correlation of
findings with the deployment that introduced them, a remediation proposal that
is bound to the failing deployment revision, and a rollback path that returns
the workload to a known good revision. Phase 2 also introduces a policy layer
that decides which remediation kinds each role may approve.

## Proof of concept run

The proof of concept runs against a local Kubernetes cluster and a personal
Azure DevOps project. The steps are in [RUNBOOK.md](RUNBOOK.md). The suite in
this repository covers the parts that do not need a live cluster: detection,
generation, the Azure DevOps payload contract, the approval gates and the
HTTP portal.
