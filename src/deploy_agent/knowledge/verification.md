# Verification

## The checks on the artifacts

| Check | What passes it | Why it matters |
| --- | --- | --- |
| the container file does not run as root | a `USER` line in the runtime stage | a root container turns an application bug into a compromise of the machine |
| every command in the container file exists | the program is one the image carries | a misspelled program fails at build time, in an agent log nobody reads |
| the pipeline logs in before it pushes | `Docker@2 login` comes before `buildAndPush` | an anonymous push fails, or pushes to the wrong registry |
| the deploy waits for the build | `dependsOn: Build` and `condition: succeeded()` | the cluster would pull an image that was never pushed |
| the manifests parse and declare a kind | each file is valid YAML with `kind` | a malformed manifest fails at apply time |
| no credential is in any artifact | no token, password or connection string | a published artifact is read by every reviewer and every build agent |
| every name is a DNS-1123 name | lowercase letters, digits and dashes | the API server refuses the rest, at apply time |
| the start command names a file the repository carries | the file is in the repository | the container exits at once, with a message that looks like a bug in the application |
| every required module is declared | the manifest declares what the source requires | the same, one layer later |
| the build context carries no credential | the `.dockerignore` excludes the environment files at every depth, and a scan of the context finds no key | a credential in a layer is readable on every node that pulls the image |
| the image serves the port the plan states | the `EXPOSE` of the container file, the port of the manifest and the port of the server agree | a probe on another port waits for an answer that never comes, and the rollout times out |
| the probes and the application do not share a budget | the health route is not behind a rate limiter, the plan says so when it is, and the probes stay inside its budget | the probes come from the node, so they share the counter of every pod on it, and a restarted pod is a pod that was never checked |
| the plan was reviewed | the job record carries the advice, or the reason there is none | an empty review that explains itself is not the same as a review that found nothing |
| a proposed action can fix the finding | the cause is not in the repository | a rollout restart of a container that misses a module repeats the failure, and the approval it asks for is wasted |

## Reading the pipeline shape

The order of the stages carries the order of the dependencies: checkout,
then login, then build and push, then apply. A pipeline that pushes in the
deploy stage has a window where the cluster pulls an image that is not
there yet, and the failure looks like a registry problem.

## The reproduce check

Rebuild the artifacts from a fresh clone of the repository and compare every
file with the published one. The image tag is excluded: it carries the
time of the deployment and is the identity of a deployment rather than a
part of the result.

The comparison catches two different faults: an artifact that was edited by
hand after it was published, and a generator that is not deterministic. The
second one is the reason the artifacts come from templates and never from
the output of a model.

## Proving the deployment

1. Wait for the rollout of the workload, not for the pods to be created.
2. Read the application back on its own address and wait for the answer.
   A pod that is running is not an application that serves.
3. Hand over the address only when it answers, and name the reason when it
   does not: `the workload was deployed, but http://localhost:8080 does not
   answer: ConnectError: connection refused`.
4. A deployment without an answer carries no address at all. An address
   that does not work costs the reader more time than a missing address.

When the address is a port forward, the tunnel belongs to the agent: it
opens it, it proves the address on it, and it prints the command that stops
it, so the address stays live as long as the deployment does.

## The observation

After the deployment, read the pods, the events and the logs of the
workload, and classify what they say. The remediation that follows is
chosen from a fixed list, and it waits for an approval that names the
person who accepted it.

The difference between a finding and a fact is what a human has to read:
`the pod is not ready` is a symptom, `the container exits with
MODULE_NOT_FOUND: '@supabase/supabase-js'` is the cause, and only the
second one can be acted on.
