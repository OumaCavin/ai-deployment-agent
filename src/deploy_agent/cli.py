"""Command line interface for the deployment agent."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import Settings
from .models import DeploymentRequest, RepositoryRef
from .orchestrator import DeploymentAgent


def _load_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _save_json(path: str | None, payload: dict) -> None:
    if not path:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deploy-agent",
        description="Plan, execute and observe zero-touch deployments.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="build a deployment plan without touching cloud systems")
    plan.add_argument("--repo", required=True, help="repository URL or local path")
    plan.add_argument("--provider", default="bitbucket", choices=["bitbucket", "local"])
    plan.add_argument("--branch", default="main")
    plan.add_argument("--service", required=True, help="service name used for workloads and URLs")
    plan.add_argument("--namespace", default="default")
    plan.add_argument("--port", type=int, default=0)
    plan.add_argument("--image-repository", default="")
    plan.add_argument("--host", default="", help="public host name for the ingress")
    plan.add_argument("--workspace-repo", default="", help="repository that holds generated artifacts")
    plan.add_argument("--source-endpoint", default="", help="Bitbucket Cloud service connection name")
    plan.add_argument("--registry-endpoint", default="", help="container registry service connection")
    plan.add_argument("--cluster-endpoint", default="", help="Kubernetes service connection name")
    plan.add_argument("--output", default="", help="write the plan to this file")

    publish = sub.add_parser("publish", help="write generated artifacts into a workspace checkout")
    publish.add_argument("--plan", required=True)
    publish.add_argument("--destination", required=True)

    execute = sub.add_parser("execute", help="create and run the pipeline after approval")
    execute.add_argument("--plan", required=True)
    execute.add_argument("--approver", required=True)
    execute.add_argument("--output", default="")

    observe = sub.add_parser("observe", help="collect cluster signals and diagnose findings")
    observe.add_argument("--job", required=True)
    observe.add_argument("--output", default="")

    remediate = sub.add_parser("remediate", help="apply one approved remediation action")
    remediate.add_argument("--job", required=True)
    remediate.add_argument("--action", required=True)
    remediate.add_argument("--approver", required=True)
    remediate.add_argument("--output", default="")

    serve = sub.add_parser("serve", help="start the web portal")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point for the command line interface."""
    args = build_parser().parse_args(argv)
    settings = Settings.from_env()
    agent = DeploymentAgent(settings)

    if args.command == "plan":
        workspace = args.workspace_repo
        request = DeploymentRequest(
            repository=RepositoryRef(provider=args.provider, url=args.repo, branch=args.branch),
            service_name=args.service,
            namespace=args.namespace,
            container_port=args.port or None,
            image_repository=args.image_repository,
            live_url_host=args.host,
            workspace_repository=(
                RepositoryRef(provider="local", url=workspace) if workspace else None
            ),
            service_connections={
                "source": args.source_endpoint,
                "registry": args.registry_endpoint,
                "cluster": args.cluster_endpoint,
            },
        )
        plan = agent.plan(request)
        agent.register_plan(plan)
        _save_json(args.output, plan.model_dump())
        print(json.dumps(plan.model_dump(), indent=2))
        return 0

    if args.command == "publish":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        agent.publish(plan, Path(args.destination))
        print(f"published {len(plan.artifacts.as_file_map())} files to {args.destination}")
        return 0

    if args.command == "execute":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        agent.register_plan(plan)
        job = agent.execute(plan, args.approver)
        _save_json(args.output, job.model_dump())
        print(json.dumps(job.model_dump(), indent=2))
        return 0

    if args.command == "observe":
        from .models import DeploymentJob

        job = DeploymentJob.model_validate(_load_json(args.job))
        result = agent.observe(job)
        _save_json(args.output, result.model_dump())
        print(json.dumps(result.model_dump(), indent=2))
        return 0

    if args.command == "remediate":
        from .models import DeploymentJob

        job = DeploymentJob.model_validate(_load_json(args.job))
        result = agent.remediate(job, args.action, args.approver)
        _save_json(args.output, result.model_dump())
        print(json.dumps(result.model_dump(), indent=2))
        return 0

    if args.command == "serve":
        import uvicorn

        uvicorn.run("deploy_agent.api:app", host=args.host, port=args.port)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
