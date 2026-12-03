# Next steps

The path from the current state to a live deployment of
oumacavin/hello-world, with the owner and the acceptance condition for each
step.

## 1. Azure DevOps project

Owner: platform team. About 30 minutes.

- Create the project that holds the pipeline.
- Create three service connections in that project:
  - Bitbucket Cloud, authorised against the oumacavin workspace. Use OAuth
    against a personal Bitbucket identity, or a username and password where the
    username is x-bitbucket-api-token-auth and the password is the Atlassian
    API token.
  - Docker Registry, pointing at the registry that receives the images.
  - Kubernetes, pointing at the target cluster and the target namespace.
- Set AZURE_DEVOPS_ORG, AZURE_DEVOPS_PROJECT and AZURE_DEVOPS_PAT in the
  environment of the agent.

Accepted when the service connection list shows all three and the Bitbucket
connection can read oumacavin/hello-world.

## 2. Publish the generated artifacts

Owner: the agent, then the developer commits them.

```bash
deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world --provider bitbucket \
  --branch main --service hello-world --namespace apps --image-repository helloworld \
  --host app.example.com --workspace-repo oumacavin/deployment-workspace \
  --workspace-repo-type bitbucket --source-endpoint bitbucket-cloud \
  --registry-endpoint acr-service-connection --cluster-endpoint kubernetes-service-connection \
  --output plan.json

deploy-agent publish --plan plan.json --destination ../deployment-workspace
git -C ../deployment-workspace add .
git -C ../deployment-workspace commit -m "feat(pipeline): add generated deployment pipeline"
git -C ../deployment-workspace push
```

Accepted when azure-pipelines.yaml, Dockerfile and the three manifests sit on
the main branch of oumacavin/deployment-workspace.

## 3. Execute the pipeline

Owner: the developer, under an approval.

```bash
deploy-agent execute --plan plan.json --approver cavin.otieno --output job.json
```

The agent creates the pipeline with the YAML configuration that points at the
published definition, queues a run and polls the build.

Accepted when the build reaches a terminal state and the job records the run
and build identifiers.

## 4. Verify the runtime

```bash
deploy-agent observe --job job.json --output job.json
```

Accepted when the pods are running, the ingress host resolves and the endpoint
answers. A deliberate failure, a port that does not match the probe, produces
a finding with a proposed action instead of a silent no-op.

## 5. Local cluster path

Owner: anyone with Docker. About 15 minutes, no cloud account needed.

```bash
kind create cluster --name deploy-agent
kubectl config use-context kind-deploy-agent
kubectl create namespace apps
kubectl apply -f ../deployment-workspace/k8s/deployment.yaml
kubectl apply -f ../deployment-workspace/k8s/service.yaml
kubectl port-forward service/hello-world -n apps 8080:80
```

Accepted when the forwarded port answers the hello world response.

## 6. Credential hygiene

- Rotate the Atlassian API token. It was pasted into a chat, so treat the
  current value as exposed.
- Keep the replacement in /workspace/.bitbucket-credentials.env, outside the
  repository, and never in a committed file.
- Give the token an expiry date and a name that says what it is for.
- Register cavin.otieno012@gmail.com as a Bitbucket email alias so the commits
  attribute to the profile.

## 7. Phase 2 increments

| Increment | Value | Effort |
| --- | --- | --- |
| Continuous log monitoring with the revision-aware rollback | closes the loop the transcript describes | medium |
| Policy layer that maps roles to the remediation kinds each may approve | turns the allowlist into an organisational rule | small |
| Automatic creation of the Azure DevOps project and the service connections | removes the last manual step in step one | medium |
| Virtual machine targets and image baking | covers the second target from the deck | large |
| A language model that drafts the remediation patch as a pull request | keeps the agent out of application source | small |

## Definition of done for the proof of concept

A developer enters a repository URL and the target coordinates, approves once,
and receives a live URL. A broken release comes back as a diagnosis with a
proposed action that a human still approves. Every step is recorded in the
audit log, and no credential ever reaches a commit.
