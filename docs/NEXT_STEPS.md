# Next steps

The path from the current state to a live deployment of
oumacavin/hello-world, with the owner and the acceptance condition for each
step.

## 1. Azure DevOps project

Owner: the developer, in the browser and then in the agent. About 30 minutes.

In the browser, once:

- Create the organization at https://dev.azure.com if there is none yet.
- Create a personal access token with the scopes vso.project_manage,
  vso.serviceendpoint_manage, vso.build_execute and vso.project.
- Put AZURE_DEVOPS_ORG, AZURE_DEVOPS_PROJECT and AZURE_DEVOPS_PAT in the
  environment file of the agent.

Then the agent creates the project and the three service connections:

```bash
deploy-agent project-create --name DeploymentPlatform
deploy-agent service-connection-create --type bitbucket --name bitbucket-cloud
deploy-agent service-connection-create --type dockerregistry --name acr-service-connection
deploy-agent service-connection-create --type kubernetes --name kubernetes-service-connection --namespace apps
```

The Bitbucket Cloud connection takes the Atlassian account email and the API
token, so the browser based OAuth consent is not needed. The Kubernetes
connection reads the kubeconfig of the target cluster. The Docker Registry
connection points at the local registry on localhost:5000 when a self-hosted
agent runs on the same machine as the kind cluster, and at Azure Container
Registry when the deployment targets a cloud cluster.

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

deploy-agent repo-clone --repo https://bitbucket.org/oumacavin/deployment-workspace \
  --destination ../deployment-workspace
deploy-agent publish --plan plan.json --destination ../deployment-workspace
git -C ../deployment-workspace add .
git -C ../deployment-workspace commit -m "feat(pipeline): add generated deployment pipeline"
git -C ../deployment-workspace push
```

Accepted when azure-pipelines.yaml, Dockerfile and the three manifests sit in
the folder of the application on the main branch of
oumacavin/deployment-workspace, for example hello-world/azure-pipelines.yaml.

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
deploy-agent observe --job job.json --plan plan.json --output job.json
```

Accepted when the pods are running, the ingress host resolves and the endpoint
answers. A deliberate failure, a port that does not match the probe, produces
a finding with a proposed action instead of a silent no-op.

## 5. Local cluster path

Owner: anyone with Docker. About 15 minutes, no cloud account needed. This is
the path to take first, because it validates the whole loop before any Azure
DevOps project exists.

```bash
kind create cluster --name kind-deploy-agent
kubectl config use-context kind-kind-deploy-agent

deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world \
  --target local \
  --service hello-world --namespace apps --image-repository helloworld \
  --host app.example.com --output plan.json

deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent
kubectl --context kind-kind-deploy-agent port-forward service/hello-world -n apps 8080:80
```

Accepted when the forwarded port answers the hello world response.

The registry variant prepares the machine for the Azure DevOps path, where the
pipeline pushes the image instead of loading it into the nodes:

```bash
./scripts/setup_local_registry.sh
deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world \
  --target local \
  --service hello-world --namespace apps --image-repository helloworld \
  --registry localhost:5000 --registry-endpoint local-registry \
  --output plan.json
deploy-agent local-deploy --plan plan.json --cluster kind-deploy-agent
```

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
| Image baking for the machine path | takes the push to the registry out of the deployment to a machine | medium |
| A language model that drafts the remediation patch as a pull request | keeps the agent out of application source | small |

## Definition of done for the proof of concept

A developer enters a repository URL and the target coordinates, approves once,
and receives a live URL. A broken release comes back as a diagnosis with a
proposed action that a human still approves. Every step is recorded in the
audit log, and no credential ever reaches a commit.
