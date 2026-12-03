# Runbook

## Local cluster

A local cluster is the fastest way to validate the deployment half of the
loop.

```bash
kind create cluster --name deploy-agent
kubectl config use-context kind-deploy-agent
kubectl create namespace apps
```

The ingress controller is optional. Without it the agent still reports the
workload status, and the endpoint is read through a port forward:

```bash
kubectl port-forward service/hello-world -n apps 8080:80
```

## Portal

```bash
cp .env.example .env
deploy-agent serve --host 127.0.0.1 --port 8000
```

The portal reads `.env` on start up. Sourcing the file is still possible, and
an exported value always wins over the file.

Open the portal, fill in the repository fields and generate a plan. The plan
panel shows the detected stack and the validation findings. Execute the
pipeline after entering an approver name, then observe the workload to see the
findings and the proposed actions.

## Bitbucket repositories

The oumacavin workspace holds three repositories:

| Repository | Purpose |
| --- | --- |
| oumacavin/hello-world | the sample application the proof of concept deploys |
| oumacavin/deployment-workspace | the generated Dockerfile, pipeline and manifests |
| oumacavin/ai-deployment-agent | the agent itself, mirrored from GitHub |

## Bitbucket credentials

Create an Atlassian API token in account settings, choose the Bitbucket app and
grant read:repository:bitbucket, write:repository:bitbucket,
admin:repository:bitbucket and read:workspace:bitbucket. The admin scope is
only needed when the agent creates the repository through the API.

```bash
cp .env.example .env
```

```bash
BITBUCKET_WORKSPACE=oumacavin
BITBUCKET_REPOSITORY=hello-world
BITBUCKET_APP_PASSWORD=your-api-token
BITBUCKET_AUTH=bearer
BITBUCKET_USERNAME=x-bitbucket-api-token-auth
```

Only `BITBUCKET_APP_PASSWORD` is required. The workspace defaults to
`oumacavin` and the repository slug comes from the repository URL of the
request, so the agent is configured as soon as the token is present. Confirm
what the agent found:

```bash
deploy-agent doctor
```

The report states whether a token is present without printing it.

Create the repositories in the workspace, then push the sample application:

```bash
deploy-agent repo-create --repository hello-world --workspace oumacavin
deploy-agent repo-create --repository deployment-workspace --workspace oumacavin

git clone https://x-bitbucket-api-token-auth:$BITBUCKET_APP_PASSWORD@bitbucket.org/oumacavin/hello-world.git
cd hello-world
git config user.name "OumaCavin"
git config user.email "cavin.otieno012@gmail.com"
git add . && git commit -m "feat(app): add hello world sample service for the proof of concept"
git push -u origin main
```

## Azure DevOps setup

1. Create a project in the organization.
2. Create three service connections in the project:
   - Bitbucket Cloud, authorised against the oumacavin workspace that holds the
     application source.
   - Docker Registry, pointing at the container registry that receives the
     images.
   - Kubernetes, pointing at the target cluster and the target namespace.
3. Create the workspace repository that holds the generated artifacts, for
   example oumacavin/deployment-workspace, and make sure the pipeline definition is
   published into it before the pipeline is created. The repository may sit in
   Azure Repos, which is the default, or in the oumacavin Bitbucket workspace when
   the plan is built with --workspace-repo-type bitbucket.
4. Set AZURE_DEVOPS_ORG, AZURE_DEVOPS_PROJECT and AZURE_DEVOPS_PAT in the
   environment.

The personal access token needs the build and service connection scopes:
vso.build_execute and vso.serviceendpoint.

## Publish, execute, observe

```bash
deploy-agent plan --repo <bitbucket-url> --service hello-world \
  --namespace apps --image-repository helloworld --host app.example.com \
  --workspace-repo oumacavin/deployment-workspace \
  --workspace-repo-type bitbucket \
  --source-endpoint bitbucket-cloud --registry-endpoint acr \
  --cluster-endpoint aks --output plan.json

deploy-agent publish --plan plan.json --destination ../deployment-workspace
git -C ../deployment-workspace add . && git -C ../deployment-workspace commit -m "feat(pipeline): add generated deployment pipeline"
git -C ../deployment-workspace push

deploy-agent execute --plan plan.json --approver cavin.otieno --output job.json
deploy-agent observe --job job.json --output job.json
```

The observe step prints the findings and the proposed remediation actions. A
remediation runs only with an explicit approver:

```bash
deploy-agent remediate --job job.json --action <action-id> --approver cavin.otieno
```

## Troubleshooting

| Symptom | Cause | Action |
| --- | --- | --- |
| The agent reports that the Bitbucket client is not configured | no credential was found in the shell or in the environment file | add `BITBUCKET_APP_PASSWORD` to `.env` and run `deploy-agent doctor` |
| The clone of a private repository is rejected | the token has expired or lacks the read scope | rotate the token and confirm the read:repository:bitbucket scope |
| Pipeline creation returns 400 | the definition is not in a repository the organization can read | publish the artifacts first, then create the pipeline |
| The build fails at the checkout step | the Bitbucket Cloud service connection is missing or expired | refresh the service connection |
| The build fails at the Docker task | the registry service connection cannot reach the registry | check the registry login and the image repository name |
| The deploy task reports a manifest error | the published manifests are out of date | republish and rerun the pipeline |
| The agent reports an image pull failure | the cluster cannot authenticate to the registry | create the image pull secret or attach the registry to the cluster |
