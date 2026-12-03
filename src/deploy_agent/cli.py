"""Command line interface for the deployment agent."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .config import Settings
from .envfile import find_env_file, load_env_file
from .errors import ConfigurationError
from .integrations.azure_devops import AzureDevOpsError
from .integrations.service_connections import (
    bitbucket_endpoint,
    docker_registry_endpoint,
    kubernetes_endpoint,
    missing_parameters,
    read_kubeconfig,
    redact_endpoint,
    required_parameters,
    scheme_requirements,
    type_descriptor,
)
from .models import DeploymentRequest, RepositoryRef
from .orchestrator import DeploymentAgent

ENV_FILE_HELP = "path to an environment file with credentials (default: ./.env)"


def _load_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _save_json(path: str | None, payload: dict) -> None:
    if not path:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _add_env_file_option(parser: argparse.ArgumentParser) -> None:
    """Accept the environment file option after the subcommand as well.

    The default is suppressed so that an option given before the subcommand is
    not overwritten by the subparser.
    """
    parser.add_argument(
        "--env-file",
        default=argparse.SUPPRESS,
        help=ENV_FILE_HELP,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deploy-agent",
        description="Plan, execute and observe zero-touch deployments.",
    )
    parser.add_argument("--env-file", default="", help=ENV_FILE_HELP)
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
    plan.add_argument(
        "--workspace-repo-type",
        default="azureReposGit",
        choices=["azureReposGit", "bitbucket"],
        help="where the artifact repository lives",
    )
    plan.add_argument("--source-endpoint", default="", help="Bitbucket Cloud service connection name")
    plan.add_argument("--registry-endpoint", default="", help="container registry service connection")
    plan.add_argument("--cluster-endpoint", default="", help="Kubernetes service connection name")
    plan.add_argument("--output", default="", help="write the plan to this file")
    _add_env_file_option(plan)

    publish = sub.add_parser("publish", help="write generated artifacts into a workspace checkout")
    publish.add_argument("--plan", required=True)
    publish.add_argument("--destination", required=True)
    _add_env_file_option(publish)

    execute = sub.add_parser("execute", help="create and run the pipeline after approval")
    execute.add_argument("--plan", required=True)
    execute.add_argument("--approver", required=True)
    execute.add_argument("--output", default="")
    _add_env_file_option(execute)

    observe = sub.add_parser("observe", help="collect cluster signals and diagnose findings")
    observe.add_argument("--job", required=True)
    observe.add_argument("--output", default="")
    _add_env_file_option(observe)

    remediate = sub.add_parser("remediate", help="apply one approved remediation action")
    remediate.add_argument("--job", required=True)
    remediate.add_argument("--action", required=True)
    remediate.add_argument("--approver", required=True)
    remediate.add_argument("--output", default="")
    _add_env_file_option(remediate)

    repo = sub.add_parser("repo-create", help="create a repository in a Bitbucket Cloud workspace")
    repo.add_argument("--repository", required=True, help="repository slug to create")
    repo.add_argument("--workspace", default="", help="Bitbucket workspace slug")
    repo.add_argument("--description", default="", help="repository description")
    repo.add_argument("--public", action="store_true", help="create a public repository")
    repo.add_argument("--output", default="")
    _add_env_file_option(repo)

    project_list = sub.add_parser("project-list", help="list the projects of the organization")
    _add_env_file_option(project_list)

    project_create = sub.add_parser("project-create", help="create a project in the organization")
    project_create.add_argument("--name", required=True, help="project name")
    project_create.add_argument("--description", default="", help="project description")
    project_create.add_argument(
        "--visibility", default="private", choices=["private", "public"], help="project visibility"
    )
    _add_env_file_option(project_create)

    types = sub.add_parser(
        "service-connection-types", help="list the service connection types of the organization"
    )
    types.add_argument("--type", default="", help="show one type only")
    _add_env_file_option(types)

    connections = sub.add_parser(
        "service-connection-list", help="list the service connections of the project"
    )
    _add_env_file_option(connections)

    connection = sub.add_parser(
        "service-connection-create", help="create a service connection in the target project"
    )
    connection.add_argument(
        "--type",
        required=True,
        choices=["dockerregistry", "kubernetes", "bitbucket"],
        help="connection type",
    )
    connection.add_argument("--name", required=True, help="name the pipeline refers to")
    connection.add_argument("--url", default="", help="login server or cluster URL")
    connection.add_argument("--username", default="", help="user name of the registry")
    connection.add_argument(
        "--email", default="", help="Atlassian account email used by a Bitbucket connection"
    )
    connection.add_argument(
        "--password-env",
        default="",
        help="environment variable that holds the secret, so it stays off the command line",
    )
    connection.add_argument("--namespace", default="", help="target namespace of the cluster")
    connection.add_argument("--kubeconfig", default="", help="path to the kubeconfig of the cluster")
    connection.add_argument("--context", default="", help="kubeconfig context of the cluster")
    connection.add_argument(
        "--accept-untrusted-certs", action="store_true", help="accept a self signed cluster certificate"
    )
    connection.add_argument("--payload", default="", help="raw service endpoint payload from a file")
    connection.add_argument(
        "--dry-run", action="store_true", help="print the payload without creating the connection"
    )
    _add_env_file_option(connection)

    doctor = sub.add_parser("doctor", help="report which integrations are configured")
    _add_env_file_option(doctor)

    serve = sub.add_parser("serve", help="start the web portal")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    _add_env_file_option(serve)

    return parser


def _doctor(settings: Settings, agent: DeploymentAgent, env_file: Path | None) -> int:
    """Report the configuration state of the agent.

    The report never prints a secret, only whether one is present.
    """
    bitbucket = settings.bitbucket
    azure_devops = settings.azure_devops
    token_present = bool(bitbucket and bitbucket.app_password)

    lines: list[str] = ["Deployment agent configuration report", ""]
    lines.append(f"  environment file : {env_file if env_file else 'not found'}")
    if bitbucket:
        detail = f"workspace {bitbucket.workspace}, {bitbucket.auth_style} authentication"
        if bitbucket.repository:
            detail += f", default repository {bitbucket.repository}"
        state = "token present" if token_present else "no token"
        if os.environ.get("BITBUCKET_EMAIL"):
            state += ", account email present"
        lines.append(f"  bitbucket cloud  : configured ({detail}, {state})")
    else:
        lines.append("  bitbucket cloud  : not configured")
    if azure_devops:
        detail = f"organization {azure_devops.organization}"
        detail += f", project {azure_devops.project}" if azure_devops.project else ", no project yet"
        detail += ", token present" if azure_devops.pat else ", no token"
        lines.append(f"  azure devops     : configured ({detail})")
    else:
        lines.append("  azure devops     : not configured")
    kubernetes = settings.kubernetes
    kubernetes_detail = f"namespace {kubernetes.namespace}"
    if kubernetes.kubeconfig:
        kubernetes_detail += f", kubeconfig {kubernetes.kubeconfig}"
    if kubernetes.context:
        kubernetes_detail += f", context {kubernetes.context}"
    lines.append(f"  kubernetes       : {kubernetes_detail}")
    lines.append(f"  language model   : {settings.llm.provider}")
    lines.append(f"  dry run          : {'on' if settings.dry_run else 'off'}")
    lines.append("")
    ready = token_present
    lines.append(f"  ready to plan against Bitbucket: {'yes' if ready else 'no'}")
    if not ready:
        lines.extend(
            [
                "",
                "  Add the credentials to a .env file next to the command and retry:",
                "      BITBUCKET_APP_PASSWORD=<atlassian-api-token>",
                "      BITBUCKET_AUTH=bearer",
                "      BITBUCKET_USERNAME=x-bitbucket-api-token-auth",
            ]
        )
    print("\n".join(lines))
    return 0 if ready else 1


def _azure_devops_client(settings: Settings):
    """Return the Azure DevOps client, or explain that it is not configured."""
    if settings.azure_devops is None:
        raise ConfigurationError(
            "Azure DevOps credentials are not configured",
            hint=(
                "Set AZURE_DEVOPS_ORG and AZURE_DEVOPS_PAT in the shell or in a .env file"
                " next to the command, then retry."
            ),
        )
    from .integrations import AzureDevOpsClient

    return AzureDevOpsClient(settings.azure_devops)


def _build_service_connection(args: argparse.Namespace) -> dict:
    """Build the service endpoint payload for the requested connection type.

    Secrets are read from the environment, never from the command line, so a
    token does not end up in the shell history or in a process listing.
    """
    if args.payload:
        return json.loads(Path(args.payload).read_text(encoding="utf-8"))

    if args.type == "dockerregistry":
        username = args.username or os.environ.get("AZURE_CONTAINER_REGISTRY_USERNAME", "")
        variable = args.password_env or "AZURE_CONTAINER_REGISTRY_PASSWORD"
        password = os.environ.get(variable, "")
        if not username or not password:
            raise ConfigurationError(
                "the container registry credentials are missing",
                hint=(
                    "Set AZURE_CONTAINER_REGISTRY_USERNAME and"
                    f" {variable}, or point --password-env at the variable that holds"
                    " the secret."
                ),
            )
        url = args.url or f"https://{username}.azurecr.io"
        return docker_registry_endpoint(
            name=args.name, url=url, username=username, password=password
        )

    if args.type == "kubernetes":
        path = args.kubeconfig or os.environ.get("KUBECONFIG", "")
        if not path:
            raise ConfigurationError(
                "no kubeconfig was found",
                hint="Set KUBECONFIG or pass --kubeconfig with the path to the cluster config.",
            )
        content, cluster_url, context = read_kubeconfig(path)
        if not (args.url or cluster_url):
            raise ConfigurationError(
                "the cluster URL could not be read from the kubeconfig",
                hint="Pass --url with the API server address of the cluster.",
            )
        return kubernetes_endpoint(
            name=args.name,
            cluster_url=args.url or cluster_url,
            namespace=args.namespace or "default",
            kubeconfig=content,
            context=args.context or context,
            accept_untrusted_certs=args.accept_untrusted_certs,
        )

    email = args.email or os.environ.get("BITBUCKET_EMAIL", "")
    variable = args.password_env or "BITBUCKET_APP_PASSWORD"
    token = os.environ.get(variable, "")
    if not email or not token:
        raise ConfigurationError(
            "the Bitbucket connection details are missing",
            hint=(
                "Set BITBUCKET_EMAIL to the email address of the Atlassian account and"
                f" {variable} to the API token, or pass --email."
            ),
        )
    return bitbucket_endpoint(name=args.name, email=email, api_token=token)


def _dispatch(
    args: argparse.Namespace,
    settings: Settings,
    agent: DeploymentAgent,
    env_file: Path | None,
) -> int:
    """Run the requested subcommand."""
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
            workspace_repository_type=args.workspace_repo_type,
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

    if args.command == "repo-create":
        from .integrations import BitbucketClient

        if settings.bitbucket is None:
            raise ConfigurationError(
                "Bitbucket credentials are not configured",
                hint=(
                    "Set BITBUCKET_APP_PASSWORD in the shell or in a .env file next to the"
                    " command, then retry."
                ),
            )
        client = BitbucketClient(settings.bitbucket)
        created = client.create_repository(
            repository_slug=args.repository,
            workspace=args.workspace,
            description=args.description,
            is_private=not args.public,
        )
        _save_json(args.output, created)
        print(json.dumps(created, indent=2))
        return 0

    if args.command == "project-list":
        client = _azure_devops_client(settings)
        for project in client.list_projects():
            print(
                f"{project.get('name', ''):<28} {project.get('visibility', ''):<8}"
                f" {project.get('state', ''):<8} {project.get('id', '')}"
            )
        return 0

    if args.command == "project-create":
        client = _azure_devops_client(settings)
        created = client.create_project(
            name=args.name, description=args.description, visibility=args.visibility
        )
        print(json.dumps(created, indent=2))
        return 0

    if args.command == "service-connection-types":
        client = _azure_devops_client(settings)
        for descriptor in client.list_service_endpoint_types(args.type):
            print(f"{descriptor.get('name', ''):<20} {descriptor.get('displayName', '')}")
            for scheme in descriptor.get("authenticationSchemes", []) or []:
                line = f"    {scheme.get('scheme', '') or 'default'}"
                required = scheme_requirements(scheme)
                if required:
                    line += f" requires {', '.join(required)}"
                print(line)
        return 0

    if args.command == "service-connection-list":
        client = _azure_devops_client(settings)
        for endpoint in client.list_service_connections():
            print(
                f"{endpoint.get('name', ''):<32} {endpoint.get('type', ''):<18}"
                f" ready={endpoint.get('isReady', '')} id={endpoint.get('id', '')}"
            )
        return 0

    if args.command == "service-connection-create":
        client = _azure_devops_client(settings)
        payload = _build_service_connection(args)
        try:
            descriptor = type_descriptor(
                client.list_service_endpoint_types(args.type), args.type
            )
        except AzureDevOpsError:
            # The payload is still worth showing, and the create call reports
            # the real problem when the organization cannot be reached.
            descriptor = None
        if descriptor is not None:
            scheme = (payload.get("authorization") or {}).get("scheme", "")
            missing = missing_parameters(payload, descriptor, scheme)
            if missing:
                available = [
                    candidate.get("scheme", "") or "default"
                    for candidate in descriptor.get("authenticationSchemes", []) or []
                ]
                raise ConfigurationError(
                    f"the {args.type} connection is missing {', '.join(missing)}",
                    hint=(
                        "Azure DevOps expects those parameters for this type. The type"
                        f" offers: {', '.join(available)}. Run 'deploy-agent"
                        " service-connection-types --type " + args.type + "' for the"
                        " exact list, or pass --payload with a document copied from the"
                        " Azure DevOps user interface."
                    ),
                )
        if args.dry_run:
            if descriptor is None:
                print(
                    "note: the live schema of this type could not be read, so the payload"
                    " was not validated",
                    file=sys.stderr,
                )
            print(json.dumps(redact_endpoint(payload), indent=2))
            return 0
        created = client.create_service_endpoint(payload)
        print(
            json.dumps(
                {
                    key: created.get(key)
                    for key in ("id", "name", "type", "isReady", "url")
                    if key in created
                },
                indent=2,
            )
        )
        return 0

    if args.command == "doctor":
        return _doctor(settings, agent, env_file)

    if args.command == "serve":
        import uvicorn

        uvicorn.run("deploy_agent.api:app", host=args.host, port=args.port)
        return 0

    return 1


def main(argv: list[str] | None = None) -> int:
    """Entry point for the command line interface."""
    args = build_parser().parse_args(argv)
    env_file = find_env_file(getattr(args, "env_file", ""))
    load_env_file(env_file)
    settings = Settings.from_env()
    agent = DeploymentAgent(settings)

    try:
        return _dispatch(args, settings, agent, env_file)
    except ConfigurationError as error:
        print(f"error: {error.message}", file=sys.stderr)
        if error.hint:
            print(f"hint: {error.hint}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
