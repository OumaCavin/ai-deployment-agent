# The portal in pictures

Every image below was captured from the running portal with a headless
browser, not mocked up. The set is published with the repository so the
README and the issue tracker can point at the same evidence.

The portal was started with:


```bash
deploy-agent serve --host 127.0.0.1 --port 8000
```

The plan in the third capture was built from the example of this
repository, `examples/hello-world`, with the local path and a
folder on this machine as the source. No credential was needed and no cloud
system was touched: the plan is a reviewable record of what the agent
intends to do.

## The portal

![The portal with the history of the deployments, the new deployment form and the workbench](screenshots/01-portal-landing.png)

## A new deployment

![A new deployment with a folder on this machine as the source](screenshots/02-portal-new-deployment.png)

## The plan

The agent detected the stack of the example, recorded the evidence of the
decision and named the finding it carries: the repository serves no health
route, so the readiness probe checks that the port answers.

![The plan of hello-world, the stack it detected and the finding it carries](screenshots/03-portal-plan.png)

## The workbench

![The whole workbench of the deployment](screenshots/04-portal-workbench.png)

## The light theme and the small screen

![The portal in the light theme](screenshots/05-portal-light.png)

![The portal on a phone](screenshots/06-portal-mobile.png)
