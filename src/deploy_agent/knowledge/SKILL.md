---
name: ci-cd-artifacts
description: |
  Turn an application repository into a container image, a CI/CD pipeline and
  Kubernetes manifests that deploy it, with the rules that keep the result
  reviewable and reproducible. Load this skill when the user asks to
  containerise an application, to write or fix a Dockerfile, to add a CI/CD
  pipeline, to produce Kubernetes manifests, or to set up a deployment for a
  repository - triggers such as "create a CI/CD", "write a Dockerfile for this
  repo", "containerise this app", "add an Azure DevOps pipeline", "generate
  the manifests", "deploy this service to Kubernetes". Every artifact is
  derived from the repository itself, never from a guess about it. Do NOT use
  it to change an application that already ships these artifacts (change the
  application instead), to troubleshoot a running cluster (that is an
  observation problem, not an artifact problem), or to write CI for a
  provider other than Azure DevOps without adapting the pipeline stage.
---

# CI/CD artifacts from a repository

## Role in this repository

These four documents are the rules this agent applies. The deterministic
generators write the artifacts; the advisory model reads the same rules, so
what it says about a plan or a failure is the advice a reviewer would give.
The agent never lets the model write an artifact, change a finding or touch
a cluster.

## Inputs to collect

Ask only for what the repository cannot answer:

- the target: the cluster, the namespace, and the host a public address carries (empty means no ingress)
- the registry the cluster pulls from, and the image name (empty means the image name is the service name)
- for the pipeline: the organisation, the project, the source and registry service connections, the branch
- the approver, when the work touches a shared system
- where a change of the source lands, when the deployment may change the source at all
- the instructions of the operator, when the advisory step needs more than the rules of the agent

Everything else is read from the repository: runtime, framework, port, build and start commands, health route, declared dependencies. See `stack-detection.md` for the per-stack facts.

## Procedure

1. **Read the repository before writing anything.**
   Detect the stack, the runtime version, the package manager, the port the application listens on, the build command, the start command and the health route. Every artifact is derived from these facts, so a guess about the stack produces an image that does not build, a probe that never answers, or a container that exits at once. A repository that holds its application in a folder of its own is detected from that folder, and the folder that was not chosen is named in the plan.

2. **Name what is missing instead of inventing it.**
   When the start command points at a file the repository does not carry, or the source requires a module the manifest does not declare, record it as a finding in the plan before anything is built. These two failures are invisible in a build log and cost the whole deployment.

3. **Keep the build context small and free of credentials.**
   The context is the whole repository, so it carries every file the repository has: the `.env` files, the CI files of another provider, the lock files, and the assets the application never serves. Exclude them with a `.dockerignore`, which is an artifact of the plan, so the exclusion travels with the build, and check what the image would carry before it is built. A credential that is copied into a layer is readable on every node that pulls the image, and it is readable by everyone who can pull it.

4. **Declare the values the application reads at startup.**
   Read the constructors and the environment reads that run before the application binds its port, in the way of the stack: `process.env`, `os.environ`, `System.getenv`, `os.Getenv` and `Environment.GetEnvironmentVariable`. Every value the application cannot start without is a finding and belongs in a Secret of the namespace, named by the Deployment and never written into it. The agent cannot invent a value: it names the secret and the keys, and the operator fills them in. The secret is created by the operator and not by an artifact, so an apply never wipes the values that are already there; the values are written to a file only the owner can read, the secret is rendered from that file and applied, and both files are removed. A value never travels in the arguments of a process, in the plan, in the job record or in the log. A value the detector cannot see is named by the operator: it is an input of the plan, so the workload reads it and the same inputs generate the same artifacts. A client library that throws on a missing key (`new Resend(undefined)`) stops the container before it serves anything, and the pod never becomes ready.

5. **Write the container file from the template of the stack.**
   Multi stage, dependencies installed only for what the runtime needs, a non-root user, the port exposed, and a start command that names a file the repository has. The rules and the per-stack templates are in `artifact-rules.md`.

6. **Write the pipeline so the order of the stages is the order of the dependencies.**
   Trigger on the branch and on pull requests to it; check out the generated artifacts and the application source through their service connections; copy the source next to the generated container file; log in to the registry, then build and push; apply the manifests in a stage that waits for the build. The image has to exist before the manifests are applied, or the cluster pulls an image that was never pushed.

7. **Write the manifests against the port the application really listens on.**
   A Deployment with a resource request and limit and both probes, a ClusterIP Service that exposes port 80 to that port, and an Ingress only when a host is published. The probe points at the route the repository serves; when it serves none, the probe checks the port, because a path the application does not answer keeps the pod from ever becoming ready.

8. **Check that the probes and the application do not fight over a budget.**
   A rate limiter in front of the health route counts the probes, and the probes come from the node, so every pod on the node shares one counter. The probes alone can exhaust it, and the pod is then restarted for the reason it was checked. Exempt the health route from the limiter in the application, and only slow the probe when the arithmetic proves the slower probe is inside the budget. A limiter that covers the health route is a finding of the plan, because a finding is cheaper than a pod that restarts itself.

9. **Keep every credential out of the artifacts.**
   No token, no password and no connection string in the container file, the pipeline, the manifests, the commit or the log. Credentials enter through service connections or the environment of the process that needs them. A published artifact is read by every reviewer and by every build agent.

10. **Change the source in a checkout, never in a cluster.**
    A cause that lives in the repository is fixed by a change of the source, and the change runs on the machine that runs the agent: the command is rebuilt by the agent from the name of the module the source requires, it runs in a checkout of the source under its own folder, and the tree of the operator is never touched. The cluster runs the image, and the image is built from the source, so the change reaches the workload when the image is built again. The change needs the name of the person who accepted it, and that approval is not the approval of the deployment. Where the change lands is a setting of the operator: the working copy, a branch of the remote repository, or both, and a target the enabled modes do not allow is refused.

11. **Check the artifacts before handing them over.**
   The container file does not run as root, every command in it exists, the pipeline logs in before it pushes and waits for the build before it deploys, the manifests parse as YAML and declare a kind, and every name is a DNS-1123 name. The checks and the commands behind them are in `verification.md`.

11. **Prove the deployment before you hand over an address.**
   Wait for the rollout, then wait for the application to answer on the address, and report the address only when it answers. A deployment without an answer is a deployment in progress, and saying so plainly costs a minute and saves a support call.

12. **Rank the steps you built, and let the model order them.**
   When a finding stands in the way, offer the steps that would fix it: the secret of the startup values, a change in the repository, a change on the cluster that the allowlist holds. The advisory model orders that list and gives a confidence, and it may only choose from the steps you built: a step it names that you do not know is dropped, so the answer carries a ranking and never a command of the model. A change in the repository is a command for the operator, because the source of an application is not yours to change, and a change on the cluster waits for an approval that names the person who accepted it.

13. **Make it reproducible.**
   The same repository and the same inputs must regenerate the same artifacts. The image tag is the identity of a deployment, so it is the one value excluded from that comparison. Rebuilding the plan from a fresh clone and comparing every artifact catches an artifact that was edited by hand after it was published.

## Output contract

Produce a reviewable set of files and the record that explains them:

| File | Holds |
| --- | --- |
| `Dockerfile` | the container file of the detected stack |
| `.dockerignore` | the files that stay out of the build context: the environment files, the CI of another provider, the assets the application never serves |
| `deploy-agent.nginx.conf` | the configuration of the server that serves a repository without a runtime, listening on the port the plan states |
| `azure-pipelines.yaml` | the pipeline that builds, pushes and deploys |
| `k8s/deployment.yaml` | the workload, its probes and its resources |
| `k8s/service.yaml` | the service in front of the workload |
| `k8s/ingress.yaml` | the ingress, only when a host is published |
| the plan | the detected facts with the evidence for each, the findings that still stand in the way, and the name of the approver |

Rules for the plan: every detected fact carries the file or the line it came from, and a fact that could not be read is a finding, not a default.

## Failure handling

- **The build fails on a missing dependency**: the source requires a module the manifest does not declare. Add it to the manifest and the lock file; do not install it inside the image, because the next build would carry a layer the manifest does not explain. The change lives in the repository, so the agent proposes no change on the cluster: the pods would come back with the same image and the same failure.
- **The pod never becomes ready**: the probe points at a route the application does not serve, or the application needs an environment value it did not receive. Read the container log before touching the probe; a relaxed probe hides a broken application instead of fixing it.
- **The cluster cannot pull the image**: the reference in the manifest does not carry the registry the pipeline pushed to, or the cluster has no pull secret. Compare the reference that was pushed with the reference in the manifest.
- **A name is refused by the API server**: Kubernetes accepts lowercase letters, digits and dashes only. An underscore in a namespace or a service name fails at apply time, so it is worth checking while the plan is written.
- **The pipeline cannot find its definition**: the definition must live in a repository the organisation can read, and it must be committed there before the pipeline is created.
- **A secret check trips**: remove the credential from the artifact and rotate it. It was in a published file, so it is exposed.

## Examples

Input: a Node and Express repository that serves `GET /api/health` on port 3000 and declares `express` in `package.json`.

The facts that come out of the repository:

```text
language: node      framework: express   runtime: 20     package manager: npm
port: 3000          install: npm install    build: (none)  start: npm start
health route: /api/health
base image: node:20-alpine
```

What the artifacts carry:

```text
Dockerfile          FROM node:20-alpine AS build ... USER node ... CMD ["sh", "-c", "npm start"]
azure-pipelines.yaml  Docker@2 buildAndPush -> KubernetesManifest@1 deploy, dependsOn: Build
k8s/deployment.yaml   readinessProbe httpGet /api/health:3000, resources 100m/256Mi/512Mi
k8s/service.yaml     ClusterIP, port 80 -> targetPort 3000
```

A repository that requires `@supabase/supabase-js` while its manifest declares `supabase` produces a finding, not a silent image: *"the source requires '@supabase/supabase-js', which the manifest does not declare; the container will not start"*.

## References

- `stack-detection.md` - the facts to read per stack, and the base images they imply
- `artifact-rules.md` - the contract of the container file, the pipeline and the manifests
- `verification.md` - the checks to run, and the reproduce comparison
