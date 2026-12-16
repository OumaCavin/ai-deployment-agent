"""Command line interface for the deployment agent."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import subprocess
import sys
import tempfile

from dataclasses import replace
from pathlib import Path
from typing import Sequence

from .appconfig import DEFAULT_API_VERSION, app_configuration_status, load_app_configuration
from .config import Settings
from .envfile import find_env_file, load_env_file, sanitize_environment
from .errors import ConfigurationError
from .integrations.azure_devops import AzureDevOpsError
from .integrations.azure_identity import AzureIdentityError
from .integrations.bitbucket import parse_repository_reference
from .integrations.github import GitHubClient
from .integrations.kubernetes import KubernetesError
from .prompts import CONNECTIVITY_INSTRUCTION, CONNECTIVITY_SYSTEM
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
from .generators import startup_secret_name
from .models import DeploymentRequest, KeyVaultReference, RepositoryRef
from .ngrok import public_url as ngrok_public_url
from .repositories import (
    RepositoryAccessError,
    parse_repository_url,
    service_name_from_url,
)
from .secrets import missing_keys, read_values_file, values_template
from .orchestrator import DeploymentAgent
from .validation import check_namespace, check_service_name

ENV_FILE_HELP = "path to an environment file with credentials (default: ./.env)"


def _load_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _save_json(path: str | None, payload: dict) -> None:
    if not path:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _print_live_url(job) -> None:
    """Print the address of the workload and whether it answers.

    The agent hands over an address that works, so it says whether the
    application answered on it.
    """
    if not job.live_url:
        return
    print()
    if job.extra.get("live_url_verified"):
        print(f"The application answers at {job.live_url}")
    else:
        print(
            f"The application was deployed at {job.live_url}, but it does not"
            " answer yet"
        )


def _transcript_lines(entry: dict) -> list[str]:
    """Return the lines of a step that are worth showing.

    The result lines of a command describe what the cluster did, and the
    error lines describe what went wrong. Both are shown when the step
    failed, when the command returned a non-zero code that was accepted,
    or when the step is the one whose result matters.
    """
    failed = entry.get("returncode", 0) != 0
    accepted_code = entry.get("exit_code", 0) not in (0, None)
    if not (failed or accepted_code or entry.get("show_output")):
        return []
    lines: list[str] = []
    for stream in ("stdout", "stderr"):
        text = str(entry.get(stream) or "").strip()
        if text:
            lines.extend(text.splitlines())
    return lines[:12]


def _remediation_command(action, job_path: str, plan_path: str) -> list[str]:
    """Return the copy-pasteable command that applies one action.

    The identifier of an action carries a hash, so it is never typed by hand:
    the whole command is printed and can be copied as it is.
    """
    return [
        f"deploy-agent remediate --job {job_path} --plan {plan_path} \\",
        f'  --action {action.id} --approver "$USER"',
    ]


def _print_repository_fixes(result) -> None:
    """Say where the change belongs when no action on the cluster can help.

    A cause that lives in the repository is fixed by a commit. The reader
    is told that instead of being left with an empty list of actions that
    would repeat the failure.
    """
    findings = getattr(result, "findings", []) or []
    repository = [
        finding
        for finding in findings
        if getattr(finding, "fix_scope", "") == "repository"
    ]
    if not repository:
        return
    print("", file=sys.stderr)
    print(
        "  no change on the cluster can fix this finding. The change is in"
        " the repository:",
        file=sys.stderr,
    )
    for finding in repository:
        print(f"    {finding.signature}: {finding.summary}", file=sys.stderr)
    print("", file=sys.stderr)


def _print_remediation_commands(result, args) -> None:
    """Print the command that applies every proposed remediation."""
    actions = getattr(result, "remediation", []) or []
    if not actions:
        _print_repository_fixes(result)
        return
    plan_path = args.plan or "<the plan file>"
    print("", file=sys.stderr)
    print("  a remediation is proposed. It needs an explicit approval:", file=sys.stderr)
    for action in actions:
        print(f"    {action.id}", file=sys.stderr)
        print(f"      {action.description} (risk {action.risk})", file=sys.stderr)
        for line in _remediation_command(action, args.job, plan_path):
            print(f"      {line}", file=sys.stderr)
        print("", file=sys.stderr)


def _print_available_actions(job, args) -> None:
    """Print every action the job knows, with the command that applies it."""
    if not job.remediation:
        print("  the job carries no remediation actions.", file=sys.stderr)
        print(
            "  run 'deploy-agent observe --job <the job file> --plan <the plan file>'"
            " first, so the findings and their actions are recorded.",
            file=sys.stderr,
        )
        return
    plan_path = args.plan or "<the plan file>"
    print("  the available actions are:", file=sys.stderr)
    for action in job.remediation:
        print(f"    {action.id}", file=sys.stderr)
        print(f"      {action.description} (risk {action.risk})", file=sys.stderr)
        for line in _remediation_command(action, args.job, plan_path):
            print(f"      {line}", file=sys.stderr)
        print("", file=sys.stderr)


def _read_values(path: str, keys: Sequence[str]) -> dict[str, str]:
    """Return the values the application reads.

    The values come from a file when one is named, and are asked for
    when it is not. The input is hidden, so a value never appears on the
    screen of the operator or in the arguments of a process.
    """
    if path:
        return read_values_file(Path(path).expanduser())
    values: dict[str, str] = {}
    print("The application reads these values. The input is hidden.")
    for key in keys:
        try:
            values[key] = getpass.getpass(f"  {key}: ")
        except (EOFError, KeyboardInterrupt):
            # The input ended before the values were there, so the
            # operator is told what to do instead of a trace.
            raise ConfigurationError(
                "the values were not entered",
                hint=(
                    "Name a file with the KEY=value lines with --values-file,"
                    " for example --values-file values.env"
                ),
            ) from None
    return values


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
    plan.add_argument(
        "--provider",
        default="auto",
        choices=["auto", "bitbucket", "github", "local"],
        help="where the source lives (default: read from the address)",
    )
    plan.add_argument(
        "--token-env",
        default="",
        help="environment variable that holds the repository token",
    )
    plan.add_argument(
        "--branch",
        default="",
        help="branch to build from (default: the branch the repository publishes)",
    )
    plan.add_argument(
        "--change-target",
        default="",
        choices=["", "local", "remote", "both"],
        help="where a change of the source lands (default: the configured target)",
    )
    plan.add_argument(
        "--service",
        default="",
        help="service name used for workloads and URLs (default: the name of the repository)",
    )
    plan.add_argument(
        "--target",
        default="cloud",
        choices=["local", "cloud", "vm"],
        help="which deployment path the plan is built for",
    )
    plan.add_argument(
        "--namespace",
        default="",
        help="target namespace (default: the namespace of the chosen path)",
    )
    plan.add_argument("--port", type=int, default=0)
    plan.add_argument("--image-repository", default="")
    plan.add_argument(
        "--registry",
        default="",
        help="registry host that holds the image, for example localhost:5000",
    )
    plan.add_argument("--host", default="", help="public host name for the ingress")
    plan.add_argument(
        "--kubeconfig",
        default="",
        help="path of the kubeconfig of the target cluster",
    )
    plan.add_argument(
        "--context",
        default="",
        help="kubeconfig context of the target cluster",
    )
    plan.add_argument(
        "--target-environment",
        default="",
        help="name of the target environment (default: the ENVIRONMENT variable)",
    )
    plan.add_argument("--workspace-repo", default="", help="repository that holds generated artifacts")
    plan.add_argument(
        "--workspace-path",
        default="",
        help="folder of the application inside the workspace repository"
        " (default: the name of the service)",
    )
    plan.add_argument(
        "--workspace-repo-type",
        default="azureReposGit",
        choices=["azureReposGit", "bitbucket"],
        help="where the artifact repository lives",
    )
    plan.add_argument("--source-endpoint", default="", help="Bitbucket Cloud service connection name")
    plan.add_argument("--registry-endpoint", default="", help="container registry service connection")
    plan.add_argument("--cluster-endpoint", default="", help="Kubernetes service connection name")
    plan.add_argument(
        "--keyvault-reference",
        action="append",
        default=[],
        metavar="NAME=VAULT/SECRET[/VERSION]",
        help=(
            "a value the application reads that lives in Azure Key Vault"
            " (the cloud path); the value itself never travels with the"
            " command"
        ),
    )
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
    execute.add_argument(
        "--timeout", type=int, default=900, help="seconds to wait for the run"
    )
    _add_env_file_option(execute)

    observe = sub.add_parser("observe", help="collect cluster signals and diagnose findings")
    observe.add_argument("--job", required=True)
    observe.add_argument(
        "--plan",
        default="",
        help="plan file the job was built from, needed to find the target workload",
    )
    observe.add_argument("--output", default="")
    observe.add_argument(
        "--token-env",
        default="",
        help="environment variable that holds the repository token",
    )
    observe.add_argument(
        "--log-tail",
        type=int,
        default=500,
        help="number of log lines the observation reads",
    )
    _add_env_file_option(observe)

    remediate = sub.add_parser("remediate", help="apply one approved remediation action")
    remediate.add_argument("--job", required=True)
    remediate.add_argument("--plan", default="", help="plan file the job was built from")
    remediate.add_argument(
        "--action",
        default="",
        help=(
            "identifier of the action to apply, for example"
            " out_of_memory-ab12cd34ef-increase_memory_limit. The kind of the"
            " action, for example increase_memory_limit, is accepted as well."
        ),
    )
    remediate.add_argument("--approver", required=True, help="name of the person who approves")
    remediate.add_argument(
        "--output",
        default="",
        help="write the job record to this file (default: the job file)",
    )
    _add_env_file_option(remediate)

    verify = sub.add_parser(
        "verify",
        help="check that a deployment works and that the repository reproduces it",
    )
    verify.add_argument("--plan", required=True, help="plan file the deployment was built from")
    verify.add_argument("--job", default="", help="job file of the deployment")
    verify.add_argument(
        "--destination",
        default="",
        help="checkout of the workspace repository to compare the committed files with",
    )
    verify.add_argument("--url", default="", help="address the workload answers on")
    verify.add_argument(
        "--token-env",
        default="",
        help="environment variable that holds the repository token",
    )
    verify.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="seconds the probe waits for the workload",
    )
    verify.add_argument("--output", default="", help="write the report to this file")
    _add_env_file_option(verify)

    validate = sub.add_parser(
        "validate-repo",
        help="check that a repository can be read before anything is generated",
    )
    validate.add_argument("--repo", required=True, help="repository address")
    validate.add_argument("--branch", default="", help="branch to read")
    validate.add_argument(
        "--provider",
        default="auto",
        choices=["auto", "bitbucket", "github"],
        help="where the source lives (default: read from the address)",
    )
    validate.add_argument(
        "--token-env",
        default="",
        help="environment variable that holds the repository token",
    )
    _add_env_file_option(validate)

    repo = sub.add_parser("repo-create", help="create a repository in a Bitbucket Cloud workspace")
    repo.add_argument("--repository", required=True, help="repository slug to create")
    repo.add_argument("--workspace", default="", help="Bitbucket workspace slug")
    repo.add_argument("--description", default="", help="repository description")
    repo.add_argument("--public", action="store_true", help="create a public repository")
    repo.add_argument("--output", default="")
    _add_env_file_option(repo)

    repo_clone = sub.add_parser(
        "repo-clone", help="clone a repository into a checkout of the workspace"
    )
    repo_clone.add_argument("--repo", required=True, help="repository address")
    repo_clone.add_argument(
        "--destination", required=True, help="directory the checkout is written to"
    )
    repo_clone.add_argument("--branch", default="", help="branch to check out")
    repo_clone.add_argument(
        "--provider",
        default="auto",
        choices=["auto", "bitbucket", "github"],
        help="where the source lives (default: read from the address)",
    )
    repo_clone.add_argument(
        "--token-env",
        default="",
        help="environment variable that holds the repository token",
    )
    _add_env_file_option(repo_clone)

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

    local = sub.add_parser(
        "local-deploy",
        help="build the image, load it into a local cluster and apply the manifests",
    )
    local.add_argument("--plan", required=True, help="plan file produced by the plan command")
    local.add_argument("--output", default="", help="write the deployment job to this file")
    local.add_argument(
        "--cluster",
        default="",
        help="name of the local cluster (default: the local profile)",
    )
    local.add_argument("--namespace", default="", help="target namespace")
    local.add_argument("--context", default="", help="kubeconfig context")
    local.add_argument(
        "--kubeconfig",
        default="",
        help="path of the kubeconfig of the target cluster",
    )
    local.add_argument(
        "--token-env",
        default="",
        help="environment variable that holds the repository token",
    )
    local.add_argument(
        "--port",
        type=int,
        default=0,
        help="local port of the port forward (default: the local profile)",
    )
    local.add_argument(
        "--dry-run", action="store_true", help="print the commands without running them"
    )
    local.add_argument(
        "--rollout-timeout",
        type=int,
        default=180,
        help="seconds to wait for the rollout before the step is a failure",
    )
    _add_env_file_option(local)

    machine = sub.add_parser(
        "vm-deploy",
        help="build the image, push it and start the container on a virtual machine",
    )
    machine.add_argument("--plan", required=True, help="plan file produced by the plan command")
    machine.add_argument("--output", default="", help="write the deployment job to this file")
    machine.add_argument("--approver", default="", help="name of the person who approved it")
    machine.add_argument(
        "--host",
        default="",
        help="address of the machine (default: the virtual machine profile)",
    )
    machine.add_argument(
        "--token-env",
        default="",
        help="environment variable that holds the repository token",
    )
    machine.add_argument(
        "--dry-run", action="store_true", help="print the commands without running them"
    )
    _add_env_file_option(machine)

    secret_show = sub.add_parser(
        "secret-show",
        help="list the values the application reads and the secret that holds them",
    )
    secret_show.add_argument("--plan", required=True, help="plan file produced by the plan command")
    secret_show.add_argument("--output", default="", help="write the report to this file")
    _add_env_file_option(secret_show)

    secret_template = sub.add_parser(
        "secret-template",
        help="write a file with the names of the values the application reads",
    )
    secret_template.add_argument("--plan", required=True, help="plan file produced by the plan command")
    secret_template.add_argument("--output", default="", help="write the template to this file")
    _add_env_file_option(secret_template)

    secret_set = sub.add_parser(
        "secret-set",
        help="create the secret that holds the values the application reads",
    )
    secret_set.add_argument("--plan", required=True, help="plan file produced by the plan command")
    secret_set.add_argument(
        "--values-file",
        default="",
        help="file with the KEY=value lines; the values are asked for when it is empty",
    )
    secret_set.add_argument("--approver", default="", help="name of the person who approved it")
    secret_set.add_argument(
        "--dry-run", action="store_true", help="print what would happen without doing it"
    )
    _add_env_file_option(secret_set)

    repository_step = sub.add_parser(
        "repository-step",
        help="run a step that changes the source of the application",
    )
    repository_step.add_argument(
        "--plan", required=True, help="plan file produced by the plan command"
    )
    repository_step.add_argument(
        "--step",
        default="",
        help="the step to run, for example declare:helmet",
    )
    repository_step.add_argument(
        "--approver", default="", help="name of the person who accepted the change"
    )
    repository_step.add_argument(
        "--publish",
        action="store_true",
        help="push the change to a branch of the repository",
    )
    repository_step.add_argument(
        "--dry-run",
        action="store_true",
        help="print the command of the step without running it",
    )
    repository_step.add_argument(
        "--token-env",
        default="",
        help="environment variable that holds the repository token",
    )
    _add_env_file_option(repository_step)

    azure_identity = sub.add_parser(
        "azure-identity",
        help="create the Azure identity, the federated credential and the role of the workload",
    )
    azure_identity.add_argument(
        "--plan", required=True, help="plan file produced by the plan command"
    )
    azure_identity.add_argument(
        "--approver", default="", help="name of the person who approved it"
    )
    azure_identity.add_argument(
        "--dry-run",
        action="store_true",
        help="print what would happen without doing it",
    )
    _add_env_file_option(azure_identity)

    doctor = sub.add_parser("doctor", help="report which integrations are configured")
    _add_env_file_option(doctor)

    model_check = sub.add_parser(
        "model-check", help="call the advisory model once and report the answer"
    )
    _add_env_file_option(model_check)

    guidance = sub.add_parser(
        "guidance",
        help="ask the advisory model what a plan misses, according to the rules",
    )
    guidance.add_argument("--plan", required=True, help="plan file the review is about")
    guidance.add_argument("--output", default="", help="write the advice to this file")
    _add_env_file_option(guidance)

    prompt_show = sub.add_parser(
        "prompt-show",
        help="show the prompts of the agent and the instructions of a deployment",
    )
    prompt_show.add_argument(
        "--plan", default="", help="plan file the deployment is about"
    )
    _add_env_file_option(prompt_show)

    prompt_add = sub.add_parser(
        "prompt-add",
        help="add an instruction to the advisory step of a deployment",
    )
    prompt_add.add_argument(
        "--plan", required=True, help="plan file the deployment is about"
    )
    prompt_add.add_argument(
        "--text", required=True, help="the instruction the model reads"
    )
    _add_env_file_option(prompt_add)

    deployments = sub.add_parser(
        "deployments",
        help="show the deployments of the agent and the state of each one",
    )
    deployments.add_argument(
        "--service", default="", help="only the deployments of this service"
    )
    deployments.add_argument(
        "--target",
        default="",
        choices=["", "local", "cloud", "vm"],
        help="only the deployments of this path",
    )
    deployments.add_argument(
        "--status", default="", help="only the deployments in this state"
    )
    deployments.add_argument(
        "--limit", type=int, default=0, help="how many deployments to show"
    )
    deployments.add_argument(
        "--output", default="", help="write the deployments to this file"
    )
    _add_env_file_option(deployments)

    deployment_show = sub.add_parser(
        "deployment-show",
        help="show one deployment of the history",
    )
    deployment_show.add_argument(
        "--id", required=True, help="the identifier of the deployment"
    )
    deployment_show.add_argument(
        "--output", default="", help="write the deployment to this file"
    )
    _add_env_file_option(deployment_show)

    environment = sub.add_parser(
        "environment",
        help="build the plan of the environment of a branch",
    )
    environment.add_argument(
        "--plan", required=True, help="plan file the environment is built from"
    )
    environment.add_argument(
        "--branch", required=True, help="branch that holds the environment"
    )
    environment.add_argument(
        "--token-env",
        default="",
        help="environment variable that holds the repository token",
    )
    environment.add_argument(
        "--output", default="", help="write the plan of the environment to this file"
    )
    _add_env_file_option(environment)

    public = sub.add_parser(
        "public-url",
        help="print the public address of the local workload, when a tunnel carries it",
    )
    public.add_argument(
        "--local-port",
        type=int,
        default=0,
        help="the port the tunnel forwards to (default: the port of the local path)",
    )
    public.add_argument(
        "--api-port",
        type=int,
        default=0,
        help="the port of the local API of ngrok (default: 4040)",
    )
    _add_env_file_option(public)

    serve = sub.add_parser("serve", help="start the web portal")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    _add_env_file_option(serve)

    return parser


def _llm_detail(settings: Settings, agent: DeploymentAgent) -> str:
    """Describe the advisory language model in one line.

    The model only explains findings. It never selects a remediation and
    never produces an artifact, so the report says what it is and whether
    it can be called.
    """
    llm = settings.llm
    if llm.provider == "disabled":
        return "disabled"
    detail = llm.provider
    if llm.provider == "azure":
        detail += f", deployment {llm.deployment or llm.model or 'not set'}"
    elif llm.model:
        detail += f", model {llm.model}"
    if agent.llm_available:
        detail += ", ready"
    else:
        detail += ", not usable: " + agent.llm.unavailable_reason()
    return detail


def _model_check(settings: Settings, agent: DeploymentAgent) -> int:
    """Call the advisory model once and report what it answered.

    The probe carries no repository content and no cluster data: it proves
    that the key, the endpoint, the deployment and the api version answer,
    and it is the only way to check the model before a cluster exists. The
    key is never printed and nothing is changed by the call.
    """
    llm = settings.llm
    if llm.provider == "disabled":
        print("  language model   : disabled")
        print(
            "  the advisory step is off: set the endpoint and the key in the"
            " environment file, or set LLM_PROVIDER to one of azure, openai,"
            " anthropic, gemini or ollama"
        )
        return 1
    if not agent.llm_available:
        print(f"  language model   : {llm.provider}, not usable")
        print(f"  {agent.llm.unavailable_reason()}")
        return 1
    print(
        f"  language model   : {llm.provider}, deployment"
        f" {llm.deployment or llm.model or 'not set'}"
    )
    print(f"  endpoint         : {llm.base_url}")
    result = agent.llm.complete_json(
        system=CONNECTIVITY_SYSTEM,
        payload={"probe": "the endpoint answers"},
        instruction=CONNECTIVITY_INSTRUCTION,
    )
    if result is None:
        print("  the endpoint did not answer")
        if agent.llm.last_error:
            print(f"  last call failed : {agent.llm.last_error}")
        return 1
    print(f"  the endpoint answered: {result.get('status', 'ok')}")
    return 0


def _app_configuration_detail() -> str:
    """Describe the optional Azure App Configuration source in one line.

    The store is read live, so the report says whether it answers and how
    many of its variables the agent understands. No value is ever shown.
    """
    connection_string = os.environ.get("AZURE_APP_CONFIG_CONNECTION_STRING", "").strip()
    if not connection_string:
        return "not configured"
    keys, error = app_configuration_status(
        connection_string,
        label=os.environ.get("AZURE_APP_CONFIG_LABEL", "").strip(),
        api_version=os.environ.get("AZURE_APP_CONFIG_API_VERSION", DEFAULT_API_VERSION).strip(),
    )
    if error:
        if error.startswith("HTTP"):
            return f"refused ({error})"
        return f"not reachable ({error})"
    return f"reachable, {len(keys)} variables the agent uses"


def _local_context(agent, settings: Settings) -> str:
    """Return the context of the local cluster, if the agent knows one."""
    configured = settings.local.context.strip()
    if configured and configured in agent.kubernetes.contexts():
        return configured
    return agent.kubernetes.current_context()


def _local_detail(settings: Settings, agent: DeploymentAgent) -> str:
    """Describe the configuration of the local path in one line."""
    local = settings.local
    registry = local.registry or "none, the image is loaded into the cluster"
    detail = (
        f"cluster {local.cluster}, namespace {local.namespace}, "
        f"registry {registry}, port {local.port}"
    )
    if local.kubeconfig:
        detail += f", kubeconfig {local.kubeconfig}"
    context = _local_context(agent, settings)
    if context:
        detail += f", context {context}"
    return detail


def _local_ready(settings: Settings, agent: DeploymentAgent) -> str:
    """Say whether the local path can reach its cluster."""
    context = _local_context(agent, settings)
    if not context:
        return "no (no kubeconfig context was found)"
    code, _ = agent.kubernetes.probe(["get", "nodes"], context=context)
    if code != 0:
        return f"no (the cluster of the context {context} does not answer)"
    return "yes"


def _cloud_detail(settings: Settings) -> str:
    """Describe the configuration of the cloud path in one line."""
    cloud = settings.cloud
    parts: list[str] = []
    if settings.azure_devops:
        parts.append(f"organization {settings.azure_devops.organization}")
        parts.append(f"project {settings.azure_devops.project or 'not set'}")
        parts.append("token present" if settings.azure_devops.pat else "no token")
    else:
        parts.append("organization not configured")
    parts.append(
        f"connections {cloud.source_connection} / {cloud.registry_connection}"
        f" / {cloud.cluster_connection}"
    )
    parts.append(f"namespace {cloud.namespace}")
    if cloud.kubeconfig:
        parts.append(f"kubeconfig {cloud.kubeconfig}")
    if cloud.context:
        parts.append(f"context {cloud.context}")
    return ", ".join(parts)


def _cloud_ready(settings: Settings) -> str:
    """Say whether the cloud path can create a pipeline."""
    if settings.azure_devops is None:
        return "no (AZURE_DEVOPS_ORG and AZURE_DEVOPS_PAT are missing)"
    if not settings.azure_devops.pat:
        return "no (the personal access token is missing)"
    return "yes"


def _token_from(env_name: str = "", provider: str = "") -> str:
    """Return the repository token from the environment.

    The token is never read from the command line, so it never reaches the
    shell history or the list of processes.
    """
    if env_name:
        return os.environ.get(env_name, "").strip()
    if provider == "github":
        return (
            os.environ.get("GITHUB_TOKEN", "").strip()
            or os.environ.get("GH_TOKEN", "").strip()
        )
    if provider == "bitbucket":
        return os.environ.get("BITBUCKET_APP_PASSWORD", "").strip()
    return ""


def _resolve_provider(requested: str, url: str, settings: Settings) -> str:
    """Decide which connector reads the source of a request.

    The address decides it, so a team submits the address of its own
    repository and never chooses a provider from a list.
    """
    if requested and requested != "auto":
        return requested
    if url.startswith(("/", "./", "../", "~/")) or Path(url).expanduser().exists():
        return "local"
    workspace = settings.bitbucket.workspace if settings.bitbucket else ""
    try:
        return parse_repository_url(url, default_owner=workspace).provider
    except ValueError as error:
        raise ConfigurationError(
            f"the repository address could not be read: {error}",
            hint=(
                "The platform reads Bitbucket Cloud and GitHub addresses, for example"
                " https://bitbucket.org/<workspace>/<repository> or"
                " https://github.com/<owner>/<repository>."
            ),
        ) from error


def _validate_repository(args, settings: Settings, agent: DeploymentAgent) -> int:
    """Check that a repository can be read, before anything is generated.

    The check answers three questions: which provider holds the source,
    which branch it publishes and whether the credential may read it. It
    is the pre-flight of the platform, and it never prints a credential.
    """
    provider = _resolve_provider(args.provider, args.repo, settings)
    workspace = settings.bitbucket.workspace if settings.bitbucket else ""
    try:
        reference = parse_repository_url(args.repo, default_owner=workspace)
    except ValueError as error:
        raise ConfigurationError(
            f"the repository address could not be read: {error}",
            hint="Use a Bitbucket Cloud or a GitHub address.",
        ) from error
    if reference.provider != provider:
        # The provider was stated, so the address is read with it even
        # when the host of the address says something else.
        reference = replace(reference, provider=provider)

    token = _token_from(args.token_env, reference.provider)
    outcome = agent.check_repository(reference, token, args.branch)
    lines = [
        "Repository check",
        "",
        f"  provider    : {reference.provider}",
        f"  repository  : {reference.slug}",
        f"  branch      : {outcome['branch'] or 'unknown'}",
    ]
    if outcome["accessible"]:
        lines.append("  access      : yes")
        print("\n".join(lines))
        return 0
    lines.append(f"  access      : no ({outcome['reason']})")
    print("\n".join(lines))
    return 1


def _clone_repository(args, settings: Settings) -> int:
    """Clone a repository into a checkout, with the credential out of the arguments.

    The workspace repository holds the generated artifacts, and it has to be
    a git checkout before the artifacts can be committed and pushed. The
    credential travels through an askpass helper, so it reaches neither the
    address of the clone, nor the arguments of a process, nor the history
    of the shell.
    """
    from .integrations.git import branch_of, clone as git_clone

    provider = _resolve_provider(args.provider, args.repo, settings)
    try:
        reference = parse_repository_url(args.repo)
    except ValueError as error:
        raise ConfigurationError(
            f"the repository address could not be read: {error}",
            hint="Use a Bitbucket Cloud or a GitHub address.",
        ) from error

    token = _token_from(args.token_env, provider)
    username = (
        "x-bitbucket-api-token-auth" if provider == "bitbucket" else "x-access-token"
    )
    url = f"https://{reference.clone_host}/{reference.slug}.git"
    destination = Path(args.destination)
    result = git_clone(
        url, args.branch, destination, username=username, token=token
    )
    if result.returncode != 0:
        print(f"error: the clone of {args.repo} failed", file=sys.stderr)
        for line in (result.stderr or result.stdout or "").splitlines()[:10]:
            print(f"  {line}", file=sys.stderr)
        if not token:
            print(
                "hint: no credential was found, so a private repository cannot be"
                " read. Set BITBUCKET_APP_PASSWORD or GITHUB_TOKEN in the"
                " environment file, or pass --token-env.",
                file=sys.stderr,
            )
        return 1

    _configure_push_credential(destination, username, provider)
    print(f"cloned {reference.slug} into {destination}")
    print(f"  branch      : {branch_of(destination) or 'unknown'}")
    print("  a later push reads the credential from the environment")
    return 0


def _configure_push_credential(destination: Path, username: str, provider: str) -> None:
    """Let a later push authenticate without a credential in the arguments.

    The helper reads the token from the environment when the push runs, so
    nothing is written to disk and the shell history holds no secret.
    """
    variable = "BITBUCKET_APP_PASSWORD" if provider == "bitbucket" else "GITHUB_TOKEN"
    helper = f'!f() {{ echo username={username}; echo password="${variable}"; }}; f'
    subprocess.run(
        ["git", "-C", str(destination), "config", "credential.helper", helper],
        capture_output=True,
        text=True,
        check=False,
    )


def _machine_detail(settings: Settings) -> str:
    """Describe the virtual machine profile of the agent."""
    machine = settings.vm
    if not machine.host:
        return "no machine configured"
    detail = f"host {machine.host}"
    detail += f", user {machine.user}" if machine.user else ""
    detail += f", port {machine.port}"
    detail += f", runtime {machine.runtime}"
    detail += f", registry {machine.registry}" if machine.registry else ", no registry"
    detail += f", directory {machine.directory}"
    return detail


def _machine_ready(settings: Settings) -> str:
    """Report whether the machine path can deploy."""
    machine = settings.vm
    if not machine.host:
        return "no (DEPLOY_AGENT_VM_HOST is missing)"
    if not machine.registry:
        return "no (DEPLOY_AGENT_VM_REGISTRY is missing, the machine pulls the image)"
    return "yes"


def _identity_preview(agent: DeploymentAgent, plan) -> int:
    """Say what the Azure identity step would do, without doing it.

    The names come from the plan, so the reader sees the names the step
    would use. Nothing is written to Azure.
    """
    preview = agent.identity_preview(plan)
    lines = ["The Azure identity of the workload would be:", ""]
    lines.append(f"  managed identity  : {preview['identity_name']}")
    lines.append(f"  service account   : {preview['service_account']}")
    lines.append(f"  namespace         : {preview['namespace']}")
    lines.append(f"  subject           : {preview['subject']}")
    lines.append(
        f"  resource group    : {preview['resource_group'] or 'not configured'}"
    )
    lines.append(f"  cluster           : {preview['cluster_name'] or 'not configured'}")
    lines.append(f"  vaults            : {', '.join(preview['vaults']) or 'none'}")
    if not preview["configured"]:
        lines.append("")
        lines.append(
            "The credential of Azure Resource Manager is not configured, so the"
        )
        lines.append("step cannot run yet.")
    print("\n".join(lines))
    return 0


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
    github_token = bool(
        os.environ.get("GITHUB_TOKEN", "").strip() or os.environ.get("GH_TOKEN", "").strip()
    )
    lines.append(
        "  github           : "
        + (
            "token present"
            if github_token
            else "no token, a public repository is read without one"
        )
    )
    if azure_devops:
        detail = f"organization {azure_devops.organization}"
        detail += f", project {azure_devops.project}" if azure_devops.project else ", no project yet"
        detail += ", token present" if azure_devops.pat else ", no token"
        lines.append(f"  azure devops     : configured ({detail})")
    else:
        lines.append("  azure devops     : not configured")
    identity = settings.azure_identity
    if identity:
        detail = f"subscription {identity.subscription_id}"
        if identity.resource_group:
            detail += f", resource group {identity.resource_group}"
        if identity.cluster_name:
            detail += f", cluster {identity.cluster_name}"
        detail += ", secret present" if identity.client_secret else ", no secret"
        lines.append(f"  azure identity    : configured ({detail})")
    else:
        missing = [
            name
            for name in (
                "AZURE_TENANT_ID",
                "AZURE_CLIENT_ID",
                "AZURE_CLIENT_SECRET",
                "AZURE_SUBSCRIPTION_ID",
            )
            if not os.environ.get(name, "").strip()
        ]
        detail = ", ".join(missing) if missing else "no credential"
        lines.append(f"  azure identity    : not configured ({detail})")
    lines.append("")
    lines.append(f"  local path       : {_local_detail(settings, agent)}")
    lines.append(f"    ready to deploy locally: {_local_ready(settings, agent)}")
    lines.append(f"  cloud path       : {_cloud_detail(settings)}")
    lines.append(f"    ready to deploy to the cloud: {_cloud_ready(settings)}")
    lines.append(f"  machine path     : {_machine_detail(settings)}")
    lines.append(f"    ready to deploy to the machine: {_machine_ready(settings)}")
    lines.append(f"  language model   : {_llm_detail(settings, agent)}")
    if agent.llm.last_error:
        lines.append(f"    last call failed : {agent.llm.last_error}")
    lines.append(f"  environment       : {settings.target_environment}")
    lines.append(f"  config store     : {_app_configuration_detail()}")
    lines.append(
        "  portal token     : "
        + ("required by the portal" if settings.portal_token else "not required")
    )
    lines.append(f"  dry run          : {'on' if settings.dry_run else 'off'}")
    lines.append("")
    ready = token_present or github_token
    lines.append(f"  ready to plan against Bitbucket: {'yes' if token_present else 'no'}")
    lines.append(
        f"  ready to plan against any repository: {'yes' if ready else 'no'}"
    )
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


def _local_job(
    plan,
    image: str,
    namespace: str,
    service: str,
    args,
    context: str,
    healthy: bool = True,
    port: int = 8080,
    kubeconfig: str = "",
    cluster: str = "",
):
    """Build the job record of a local deployment.

    The record has the same shape as the one the Azure DevOps path writes,
    so the observation and the remediation steps do not care which path
    produced the deployment.
    """
    import uuid

    from .models import DeploymentJob, utc_now

    return DeploymentJob(
        id=uuid.uuid4().hex[:12],
        plan_id=plan.id,
        status="deployed" if healthy else "failed",
        build_status="completed",
        build_result="succeeded" if healthy else "failed",
        live_url=f"http://localhost:{port}",
        approved_by="local",
        approved_at=utc_now(),
        extra={
            "mode": "local",
            "target": "local",
            "image": image,
            "cluster": cluster,
            "context": context,
            "kubeconfig": kubeconfig,
            "namespace": namespace,
            "service": service,
        },
    )


def _require_target(plan, expected: str) -> None:
    """Refuse a plan that was built for the other deployment path.

    The two paths carry their own configuration, so a plan that names the
    wrong one would deploy against the wrong cluster with the wrong
    registry. The plan says which path it belongs to and the command
    checks it.
    """
    target = plan.request.target
    if target == expected:
        return
    raise ConfigurationError(
        f"the plan was built for the {target} path",
        hint=(
            f"the {expected} path deploys a plan built with --target {expected}."
            f" Regenerate the plan with 'deploy-agent plan --target {expected}"
            " ...' and try again."
        ),
    )


def _agent_for(
    agent: DeploymentAgent, context: str = "", kubeconfig: str = ""
) -> DeploymentAgent:
    """Build an agent bound to the cluster a job was deployed against.

    A job records the context and the kubeconfig it was deployed
    against, so a later observation reaches the same cluster even when
    it runs in a new process, and whether that cluster belongs to the
    local path or to the cloud path.
    """
    return agent.bound_to(context, kubeconfig)


def _refuse_in_dry_run(settings: Settings) -> None:
    """Refuse a state change while the agent is in dry run mode.

    The switch has to mean something. A configuration that looks like a
    guard but changes nothing is worse than no guard at all, because it
    is trusted.
    """
    if not settings.dry_run:
        return
    raise ConfigurationError(
        "the agent is in dry run mode",
        hint=(
            "DEPLOY_AGENT_DRY_RUN is set, so nothing is changed. Remove the line"
            " from the environment file, or set it to false, and retry."
        ),
    )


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


def _build_service_connection(args: argparse.Namespace, settings: Settings) -> dict:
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
        # The connection describes the cloud cluster. The kubeconfig of the
        # local path is never used here, so a kind cluster can never end up
        # in the connection of the cloud pipeline.
        path = args.kubeconfig or settings.cloud.kubeconfig or ""
        if not path:
            raise ConfigurationError(
                "no kubeconfig was found for the cloud cluster",
                hint=(
                    "Set DEPLOY_AGENT_CLOUD_KUBECONFIG in the environment file, or"
                    " pass --kubeconfig with the path to the kubeconfig of the"
                    " cloud cluster. The kubeconfig of the local path is not used"
                    " here, so the two paths stay independent."
                ),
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
            namespace=args.namespace or settings.cloud.namespace,
            kubeconfig=content,
            context=args.context or settings.cloud.context or context,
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


def _resolve_context(agent, settings, requested: str = "") -> str:
    """Choose the kubeconfig context for a local deployment.

    An explicit request wins. A configured context is used only when the
    kubeconfig really holds it, so an example value never reaches kubectl.
    Otherwise the context kubectl uses by default is taken, which is the
    one a fresh kind cluster selects.
    """
    if requested:
        return requested
    configured = settings.local.context.strip()
    if configured and configured in agent.kubernetes.contexts():
        return configured
    return agent.kubernetes.current_context()


def _source_root(plan, agent, token: str = "") -> Path:
    """Return a checkout of the application source the plan was built from.

    The provider of the plan decides which connector reads the source, so
    the local path deploys an application of Bitbucket and an application
    of GitHub in the same way.
    """
    request = plan.request
    if request.repository.provider == "local":
        return Path(request.repository.url).resolve()
    target = Path(tempfile.mkdtemp(prefix="deploy-agent-source-"))
    return agent.checkout_source(request, target / "source", token)


def _local_deploy(args, settings, agent) -> int:
    """Build the image, load it into a local cluster and apply the manifests."""
    from .models import DeploymentPlan

    plan = DeploymentPlan.model_validate(_load_json(args.plan))
    _require_target(plan, "local")
    namespace = args.namespace or plan.request.namespace or settings.local.namespace
    cluster = args.cluster or settings.local.cluster
    image = agent.local_image_reference(plan)

    print(f"Local deployment of {plan.request.service_name}")
    print()
    print(f"  image      : {image}")
    print(f"  namespace  : {namespace}")
    print(f"  cluster    : {cluster}")
    print()

    job = agent.deploy_local(
        plan,
        approver="local",
        namespace=namespace,
        cluster=cluster,
        port=args.port or 0,
        kubeconfig=args.kubeconfig or "",
        context=args.context or "",
        dry_run=args.dry_run,
        token=_token_from(
            getattr(args, "token_env", ""), plan.request.repository.provider
        ),
        rollout_timeout=args.rollout_timeout,
    )
    extra = job.extra
    print(f"  source     : {extra['source']}")
    print()

    if args.dry_run:
        for index, step in enumerate(extra["steps"], start=1):
            print(f"  {index}. {step['purpose']}: {step['command']}")
        print()
        print("Dry run, nothing was executed.")
        return 0

    for index, entry in enumerate(extra["steps"], start=1):
        state = "ok" if entry["returncode"] == 0 else "failed"
        print(f"  {index}. {entry['purpose']}: {state}")
        print(f"     {entry['command']}")
        for line in _transcript_lines(entry):
            print(f"     {line}")
        if entry["returncode"] == 0 and entry.get("exit_code", 0) not in (0, None):
            print(
                "     the command exited with a non-zero code, but the result was"
                " accepted"
            )
    print()

    # The job is written even when the deployment failed: the observation
    # loop exists to diagnose exactly that case.
    agent.register_plan(plan)
    if args.output:
        _save_json(args.output, job.model_dump())

    failures = extra["failures"]
    if failures:
        for failure in failures:
            print(f"error: {failure}")
        if any(
            "load the image" in failure or "push the image" in failure
            for failure in failures
        ):
            print(
                "hint: create the cluster first with 'kind create cluster --name"
                f" {cluster}'"
            )
        if args.output:
            print()
            print(f"  the deployment job was written to {args.output}")
            print(
                f"  observe it with: deploy-agent observe --job {args.output}"
                " --plan <the plan file>"
            )
        return 1

    if extra.get("live_url_verified"):
        print("The workload is running and answers at:")
        print()
        print(f"  {job.live_url}")
        print()
        if extra.get("port_forward_pid"):
            print(
                "  the tunnel that carries it runs until you stop it:"
                f" kill {extra['port_forward_pid']}"
            )
    else:
        print("The workload was deployed, but it does not answer yet:")
        print()
        print(f"  {job.live_url}")
        print()
        print(f"  open the tunnel yourself with: {extra['port_forward']}")
    if args.output:
        print()
        print(f"  the deployment job was written to {args.output}")
        print(
            f"  observe it with: deploy-agent observe --job {args.output}"
            " --plan <the plan file>"
        )
    return 0


def _namespace(stated: str, profile_namespace: str) -> str:
    """Return the namespace of a plan, and refuse a name the cluster rejects.

    The namespace is where the workload lives, so it is checked while the
    plan is written: an underscore in it is refused by the API server
    when the manifests are applied.
    """
    name = (stated or "").strip() or profile_namespace
    problems = check_namespace(name)
    if problems:
        raise ConfigurationError(
            problems[0],
            hint=(
                "the namespace holds the deployment, the service and the ingress,"
                " and Kubernetes accepts a lowercase name of letters, digits and"
                " dashes."
            ),
        )
    return name


def _key_vault_references(entries: list[str]) -> list[KeyVaultReference]:
    """Read the Key Vault references of the command line.

    A reference names the value the application reads, the vault, the
    secret inside it and the version of that secret. The value itself is
    never on the command line, and it never reaches the agent.
    """
    references: list[KeyVaultReference] = []
    for entry in entries or []:
        name, _, address = entry.partition("=")
        address = address.strip()
        if address.startswith("https://"):
            address = address[len("https://") :]
        parts = [part for part in address.split("/") if part]
        if len(parts) < 2:
            raise ConfigurationError(
                "a Key Vault reference needs the address of the vault and the"
                " name of the secret in it",
                hint=(
                    "Write it as NAME=VAULT/SECRET, for example"
                    " STRIPE_SECRET_KEY=my-vault/stripe-secret."
                ),
            )
        references.append(
            KeyVaultReference(
                name=name.strip(),
                vault_uri="https://" + parts[0],
                secret_name=parts[1],
                version=parts[2] if len(parts) > 2 else "",
            )
        )
    return references


def _service_name(stated: str, repo: str) -> str:
    """Return the name of the workload of a plan.

    The name may be left out, and then the name of the repository becomes
    the name, so the same application keeps the same workload. A name the
    cluster would refuse is reported while the plan is written.
    """
    name = (stated or "").strip()
    if not name:
        name = service_name_from_url(repo)
    problems = check_service_name(name)
    if problems:
        raise ConfigurationError(
            problems[0],
            hint=(
                "the name of the workload must be a lowercase name of letters,"
                " digits and dashes, such as catalog-service."
            ),
        )
    return name


def _dispatch(
    args: argparse.Namespace,
    settings: Settings,
    agent: DeploymentAgent,
    env_file: Path | None,
) -> int:
    """Run the requested subcommand."""
    if args.command == "plan":
        workspace = args.workspace_repo
        provider = _resolve_provider(args.provider, args.repo, settings)
        profile = settings.local if args.target == "local" else settings.cloud
        service_name = _service_name(args.service, args.repo)
        namespace = _namespace(
            args.namespace,
            "default" if args.target == "vm" else profile.namespace,
        )
        if args.target == "vm":
            # The machine path carries its own coordinates: a host to
            # reach, a registry to pull the image from and no service
            # connection, because no pipeline is created.
            request = DeploymentRequest(
                repository=RepositoryRef(
                    provider=provider, url=args.repo, branch=args.branch
                ),
                service_name=service_name,
                workspace_path=args.workspace_path,
                target="vm",
                namespace=namespace,
                container_port=args.port or None,
                image_repository=args.image_repository,
                image_registry=args.registry or settings.vm.registry,
                live_url_host=args.host or settings.vm.host,
                target_environment=(
                    args.target_environment or settings.target_environment
                ),
                key_vault_references=_key_vault_references(
                    args.keyvault_reference
                ),
            )
            plan = agent.plan(request, _token_from(args.token_env, provider))
            agent.register_plan(plan)
            _save_json(args.output, plan.model_dump())
            print(json.dumps(plan.model_dump(), indent=2))
            return 0
        request = DeploymentRequest(
            repository=RepositoryRef(provider=provider, url=args.repo, branch=args.branch),
            service_name=service_name,
            workspace_path=args.workspace_path,
            target=args.target,
            namespace=namespace,
            container_port=args.port or None,
            image_repository=args.image_repository,
            image_registry=args.registry
            or (settings.local.registry if args.target == "local" else ""),
            live_url_host=args.host,
            target_environment=args.target_environment or settings.target_environment,
            kubeconfig=args.kubeconfig,
            context=args.context,
            workspace_repository=(
                RepositoryRef(provider="local", url=workspace) if workspace else None
            ),
            workspace_repository_type=args.workspace_repo_type,
            repository_change_target=args.change_target,
            service_connections={
                "source": args.source_endpoint or profile.source_connection,
                "registry": args.registry_endpoint or profile.registry_connection,
                "cluster": args.cluster_endpoint or profile.cluster_connection,
            },
            key_vault_references=_key_vault_references(args.keyvault_reference),
        )
        plan = agent.plan(request, _token_from(args.token_env, provider))
        agent.register_plan(plan)
        _save_json(args.output, plan.model_dump())
        print(json.dumps(plan.model_dump(), indent=2))
        return 0

    if args.command == "publish":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        folder = plan.request.workspace_folder
        agent.publish(plan, Path(args.destination), folder)
        print(
            f"published {len(plan.artifacts.as_file_map())} files to"
            f" {Path(args.destination) / folder}"
        )
        return 0

    if args.command == "execute":
        from .models import DeploymentPlan

        _refuse_in_dry_run(settings)
        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        _require_target(plan, "cloud")
        agent.register_plan(plan)
        job = agent.execute(plan, args.approver, wait=True, timeout=args.timeout)
        _save_json(args.output, job.model_dump())
        print(json.dumps(job.model_dump(), indent=2))
        _print_live_url(job)
        return 0

    if args.command == "observe":
        from .models import DeploymentJob, DeploymentPlan

        job = DeploymentJob.model_validate(_load_json(args.job))
        agent = _agent_for(
            agent,
            str(job.extra.get("context", "")),
            str(job.extra.get("kubeconfig", "")),
        )
        plan = None
        if args.plan:
            plan = DeploymentPlan.model_validate(_load_json(args.plan))
            agent.register_plan(plan)
        result = agent.observe(
            job,
            _token_from(args.token_env, plan.request.repository.provider) if plan else "",
            log_tail=args.log_tail,
        )
        agent.propose_remediation(result)
        _save_json(args.output, result.model_dump())
        print(json.dumps(result.model_dump(), indent=2))
        _print_remediation_commands(result, args)
        return 0

    if args.command == "remediate":
        from .models import DeploymentJob, DeploymentPlan

        _refuse_in_dry_run(settings)
        job = DeploymentJob.model_validate(_load_json(args.job))
        agent = _agent_for(
            agent,
            str(job.extra.get("context", "")),
            str(job.extra.get("kubeconfig", "")),
        )
        if args.plan:
            agent.register_plan(DeploymentPlan.model_validate(_load_json(args.plan)))
        try:
            action = agent.resolve_action(job, args.action)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            _print_available_actions(job, args)
            return 2
        result = agent.remediate(job, action.id, args.approver)
        _save_json(args.output or args.job, result.model_dump())
        print(json.dumps(result.model_dump(), indent=2))
        return 0

    if args.command == "verify":
        from .models import DeploymentJob, DeploymentPlan
        from .verify import verify as run_verification

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        agent.register_plan(plan)
        url = args.url
        if not url and args.job:
            job = DeploymentJob.model_validate(_load_json(args.job))
            url = job.live_url
        report = run_verification(
            agent,
            plan,
            destination=Path(args.destination) if args.destination else None,
            url=url,
            token=_token_from(args.token_env, plan.request.repository.provider),
            timeout=args.timeout,
        )
        print("Verification of the deployment")
        print()
        for check in report.checks:
            print(f"  {'ok  ' if check.ok else 'failed'} {check.name}")
            if check.detail:
                print(f"       {check.detail}")
            for line in check.evidence:
                print(f"       - {line}")
        print()
        if report.ok:
            print("The deployment verified.")
        else:
            print("The deployment did not verify, the checks above say why.")
        _save_json(args.output, report.as_dict())
        return 0 if report.ok else 1

    if args.command == "validate-repo":
        return _validate_repository(args, settings, agent)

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

    if args.command == "repo-clone":
        return _clone_repository(args, settings)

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
        payload = _build_service_connection(args, settings)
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

    if args.command == "local-deploy":
        return _local_deploy(args, settings, agent)

    if args.command == "vm-deploy":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        _require_target(plan, "vm")
        if not args.approver:
            raise ConfigurationError(
                "the deployment to a virtual machine requires an approver",
                hint=(
                    "Pass --approver with the name of the person who approved"
                    " the deployment."
                ),
            )
        if args.host:
            settings = replace(settings, vm=replace(settings.vm, host=args.host))
            agent = agent.bound_to_machine(settings.vm)
        job = agent.deploy_to_vm(
            plan,
            args.approver,
            _token_from(args.token_env, plan.request.repository.provider),
            dry_run=args.dry_run,
        )
        _save_json(args.output, job.model_dump())
        print(json.dumps(job.model_dump(), indent=2))
        return 1 if job.status == "failed" else 0

    if args.command == "guidance":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        advice, note = agent.guidance(plan)
        if not advice:
            print(
                "the plan was not reviewed: " + (note or "the model did not answer"),
                file=sys.stderr,
            )
            print(
                "hint: set the endpoint and the key in the environment file, then"
                " run 'deploy-agent model-check'",
                file=sys.stderr,
            )
            return 1
        print(advice)
        if args.output:
            _save_json(args.output, {"plan_id": plan.id, "guidance": advice})
        return 0

    if args.command == "prompt-show":
        from .models import DeploymentPlan
        from .prompts import as_dict

        print("The prompts of the agent:")
        for name, prompt in as_dict().items():
            print(f"  {name}: {prompt['purpose']}")
            print(f"    used by: {prompt['used_by']}")
        if args.plan:
            plan = DeploymentPlan.model_validate(_load_json(args.plan))
            extra = list(plan.request.extra_prompts)
            print()
            if not extra:
                print("This deployment adds no instruction of its own.")
            else:
                print("This deployment adds these instructions:")
                for text in extra:
                    print(f"  - {text}")
        return 0

    if args.command == "prompt-add":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        text = (args.text or "").strip()
        if not text:
            print("error: the instruction is empty", file=sys.stderr)
            return 2
        plan.request.extra_prompts.append(text)
        # The instruction is an input of the plan, so the plan file carries
        # it and the same deployment always gets the same advice.
        _save_json(args.plan, plan.model_dump())
        print(f"The deployment now carries {len(plan.request.extra_prompts)} instruction(s):")
        for line in plan.request.extra_prompts:
            print(f"  - {line}")
        print("The plan file holds them.")
        return 0

    if args.command == "deployments":
        records = agent.ledger.list(
            service=args.service.strip(),
            target=args.target.strip(),
            status=args.status.strip(),
            limit=args.limit,
        )
        if args.output:
            _save_json(
                args.output,
                {"deployments": [record.model_dump() for record in records]},
            )
            print(f"The deployments were written to {args.output}")
        if not records:
            print("The agent has no deployment yet.")
            return 0
        print("The deployments of the agent:")
        for record in records:
            print(f"  {record.id}  {record.service}  {record.status}")
            print(f"    path        : {record.target}")
            print(f"    namespace   : {record.namespace}")
            if record.environment:
                print(f"    environment : {record.environment}")
            if record.branch:
                print(f"    branch      : {record.branch}")
            if record.commit_sha:
                subject = record.commit_subject or ""
                print(f"    commit      : {record.commit_sha} {subject}".rstrip())
            if record.approver:
                print(f"    approver    : {record.approver}")
            print(f"    duration    : {record.duration_seconds:.1f}s")
            if record.live_url:
                state = "answers" if record.live_url_verified else "does not answer yet"
                print(f"    address     : {record.live_url} ({state})")
            if record.error:
                print(f"    reason      : {record.error}")
            print(f"    created     : {record.created_at}")
        return 0

    if args.command == "deployment-show":
        record = agent.ledger.get(args.id)
        if record is None:
            print(f"error: the deployment {args.id} is unknown", file=sys.stderr)
            return 2
        if args.output:
            _save_json(args.output, record.model_dump())
            print(f"The deployment was written to {args.output}")
        print(json.dumps(record.model_dump(), indent=2))
        return 0

    if args.command == "environment":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        provider = plan.request.repository.provider
        try:
            environment = agent.environment_plan(
                plan, args.branch, token=_token_from(args.token_env, provider)
            )
        except ConfigurationError as error:
            print(f"error: {error.message}", file=sys.stderr)
            if error.hint:
                print(f"hint: {error.hint}", file=sys.stderr)
            return 2
        if args.output:
            _save_json(args.output, environment.model_dump())
            print(f"The plan of the environment was written to {args.output}")
        print("The environment of the branch:")
        print(f"  environment : {environment.request.environment}")
        print(f"  namespace   : {environment.request.namespace}")
        print(f"  branch      : {environment.request.repository.branch}")
        print(
            "  address     : "
            + (environment.request.live_url_host or "the address of the path")
        )
        return 0

    if args.command == "repository-step":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        provider = plan.request.repository.provider
        if not args.publish and not args.step:
            print("error: the step to run is not named", file=sys.stderr)
            print(
                "hint: name the step, for example --step declare:helmet, or use"
                " --publish to push the change that is already in the checkout.",
                file=sys.stderr,
            )
            return 2
        if args.publish:
            try:
                published = agent.publish_repository_change(
                    plan, args.approver, token=_token_from(args.token_env, provider)
                )
            except PermissionError as error:
                print(f"error: {error}", file=sys.stderr)
                return 2
            except ConfigurationError as error:
                print(f"error: {error.message}", file=sys.stderr)
                if error.hint:
                    print(f"hint: {error.hint}", file=sys.stderr)
                return 2
            except RuntimeError as error:
                print(f"error: {error}", file=sys.stderr)
                return 2
            if published["pushed"]:
                print(
                    f"The change was pushed to the branch {published['branch']} of"
                    f" {published.get('remote') or published['provider']}."
                )
            else:
                print(
                    f"The branch {published['branch']} was not pushed:",
                    file=sys.stderr,
                )
                print(published["error"][-400:], file=sys.stderr)
                return 1
            return 0
        if args.dry_run:
            try:
                arguments = agent.repository_command(plan, args.step)
                target = agent.change_target(plan)
            except ValueError as error:
                print(f"error: {error}", file=sys.stderr)
                return 2
            except ConfigurationError as error:
                print(f"error: {error.message}", file=sys.stderr)
                if error.hint:
                    print(f"hint: {error.hint}", file=sys.stderr)
                return 2
            print("The command would run in the checkout of the source:")
            print("  " + " ".join(arguments))
            print(f"The change would land in the target {target}.")
            return 0
        try:
            result = agent.apply_repository_step(
                plan,
                args.step,
                args.approver,
                token=_token_from(args.token_env, provider),
            )
        except PermissionError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        except ConfigurationError as error:
            print(f"error: {error.message}", file=sys.stderr)
            if error.hint:
                print(f"hint: {error.hint}", file=sys.stderr)
            return 2
        except RuntimeError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        print(f"The command ran in {result['root']}:")
        print("  " + result["command"])
        if result["error"]:
            print(result["error"][-400:])
        if not result["changed"]:
            print("The command changed nothing.")
            return 0
        print("The change:")
        print(result["diff"][:2000])
        print(f"The change lands in the target {result['target']}.")
        if result["target"] in {"remote", "both"}:
            print(
                "Publish it with:"
                f" deploy-agent repository-step --plan {args.plan} --publish"
                f" --approver {args.approver}"
            )
        else:
            print(
                "A person commits and pushes it. The next deployment builds the"
                " image from this checkout."
            )
        return 0

    if args.command == "secret-show":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        keys = list(plan.stack.startup_values)
        if not keys:
            print("The application reads no value, so it needs no secret.")
            return 0
        name = startup_secret_name(plan.request.service_name)
        lines = [
            "The application reads these values before it serves:",
            "",
        ]
        lines.extend(f"  {key}" for key in keys)
        lines.extend(
            [
                "",
                f"They belong in the secret {name} in the namespace"
                f" {plan.request.namespace}.",
                "",
                "Create it with:",
                f"  deploy-agent secret-set --plan {args.plan}",
            ]
        )
        report = "\n".join(lines)
        print(report)
        if args.output:
            _save_json(
                args.output,
                {
                    "plan_id": plan.id,
                    "secret": name,
                    "namespace": plan.request.namespace,
                    "keys": keys,
                },
            )
        return 0

    if args.command == "secret-template":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        keys = list(plan.stack.startup_values)
        if not keys:
            print("The application reads no value, so it needs no secret.")
            return 0
        content = values_template(
            keys, plan.request.service_name, plan.request.namespace
        )
        if args.output:
            path = Path(args.output)
            path.write_text(content, encoding="utf-8")
            # The file will hold the values of the application, so only
            # the owner of the machine may read it.
            os.chmod(path, 0o600)
            print(f"The template was written to {path}")
            print("It holds the names of the values and no value at all.")
            print("Fill it in, then give it back to the portal or to the")
            print("secret-set command.")
            return 0
        print(content, end="")
        return 0

    if args.command == "secret-set":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        keys = list(plan.stack.startup_values)
        if not keys:
            print("The application reads no value, so it needs no secret.")
            return 0
        values = _read_values(args.values_file, keys)
        # A value the operator does not have yet is not refused: the
        # secret holds the values that were supplied, and the report
        # names the values that are still absent.
        absent = missing_keys(keys, values)
        if absent and not any((values.get(key) or "").strip() for key in keys):
            print(
                "error: no value was supplied, so there is nothing to create",
                file=sys.stderr,
            )
            return 2
        name = startup_secret_name(plan.request.service_name)
        if args.dry_run:
            print(
                f"The secret {name} would hold {len(keys)} values in the namespace"
                f" {plan.request.namespace}."
            )
            return 0
        try:
            bound = agent.bound_to_plan(plan)
        except RuntimeError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        bound.register_plan(plan)
        known = list(plan.request.declared_values)
        result = None
        status = 0
        try:
            result = bound.apply_secret(plan, values, args.approver)
        except (PermissionError, ValueError, RuntimeError) as error:
            print(f"error: {error}", file=sys.stderr)
            status = 2
        finally:
            # A value the operator declared is an input of the plan, so
            # the plan file carries it, even when the secret could not be
            # created.
            declared = [
                key for key in plan.request.declared_values if key not in known
            ]
            if declared:
                _save_json(args.plan, plan.model_dump())
                print(
                    "The plan now reads these values, and the workload reads them:"
                )
                for key in declared:
                    print(f"  {key}")
                print(
                    "Deploy again, so the workload picks them up. The plan file"
                    " holds the declaration."
                )
        if result is None:
            return status
        print(
            f"The secret {name} holds the {len(result['keys'])} values the"
            " application reads, in the namespace"
            f" {plan.request.namespace}."
        )
        if result["absent"]:
            print(
                "These values are still absent, and the application reads them:"
            )
            for key in result["absent"]:
                print(f"  {key}")
        if result.get("restarted"):
            print("The workload was restarted, so its pods read the values now.")
        else:
            print(
                "The workload was not running yet, so it reads the values when it"
                " starts."
            )
        print("The values are not in the plan, the job record or the log.")
        return 0

    if args.command == "public-url":
        port = args.local_port or settings.local.port
        api_port = args.api_port or settings.ngrok.api_port
        url = ngrok_public_url(local_port=port, api_port=api_port)
        if not url:
            print(f"error: no ngrok tunnel is open on port {port}", file=sys.stderr)
            print(
                "hint: open one with ./scripts/setup_ngrok.sh, then run this"
                " command again",
                file=sys.stderr,
            )
            return 1
        print(url)
        return 0

    if args.command == "model-check":
        return _model_check(settings, agent)

    if args.command == "azure-identity":
        from .models import DeploymentPlan

        plan = DeploymentPlan.model_validate(_load_json(args.plan))
        if args.dry_run:
            return _identity_preview(agent, plan)
        try:
            result = agent.prepare_workload_identity(plan, args.approver)
        except PermissionError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        except ConfigurationError as error:
            print(f"error: {error.message}", file=sys.stderr)
            if error.hint:
                print(f"hint: {error.hint}", file=sys.stderr)
            return 2
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        except AzureIdentityError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        # The plan carries the identity now, so the file of the plan is
        # written again and the manifests it names are the ones the
        # deployment will apply.
        _save_json(args.plan, plan.model_dump())
        print(
            f"The identity {result['identity_name']} reads the vault of the"
            f" workload, in the resource group of the environment."
        )
        print(f"  client id         : {result['client_id']}")
        print(f"  tenant id         : {result['tenant_id']}")
        print(f"  service account   : {result['service_account']}")
        print(f"  namespace         : {result['namespace']}")
        print(f"  federated credential: {result['federated_credential']}")
        print(f"  subject           : {result['subject']}")
        print(f"  issuer            : {result['issuer']}")
        print(f"  role              : {result['role']}")
        print(f"  vaults            : {', '.join(result['vaults'])}")
        print(
            "The plan was rendered again, so the manifests name the identity"
            " and the service account."
        )
        print(
            "Publish the artifacts and deploy, so the pod runs as the"
            " service account of the identity."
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
    load_app_configuration()
    sanitize_environment()
    settings = Settings.from_env()
    agent = DeploymentAgent(settings)

    try:
        return _dispatch(args, settings, agent, env_file)
    except ConfigurationError as error:
        print(f"error: {error.message}", file=sys.stderr)
        if error.hint:
            print(f"hint: {error.hint}", file=sys.stderr)
        return 2
    except KubernetesError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except PermissionError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
