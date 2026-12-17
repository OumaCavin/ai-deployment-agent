"""Domain models shared across the agent."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


def _clean_path(value: str) -> str:
    """Return a repository path that holds only safe segments.

    A folder of a repository becomes a path of the workspace repository,
    so a name that carries a separator or a placeholder would change
    where the artifacts land. Every segment is reduced to letters,
    digits and dashes.
    """
    segments: list[str] = []
    for part in (value or "").replace("\\", "/").split("/"):
        cleaned = re.sub(r"[^a-z0-9-]+", "-", part.strip().lower()).strip("-")
        if cleaned:
            segments.append(cleaned)
    return "/".join(segments)


class StackSpec(BaseModel):
    """Detected application stack and the build facts derived from it."""

    language: str
    framework: str = "unknown"
    runtime_version: str = ""
    package_manager: str = ""
    port: int = 8080
    build_command: str = ""
    start_command: str = ""
    base_image: str = ""
    evidence: list[str] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"] = "medium"
    install_command: str = ""
    build_stage_command: str = ""
    manifest_files: list[str] = Field(default_factory=list)
    runtime_note: str = ""
    # The path of a route the repository serves, used by the probes. It is
    # empty when the repository serves no such route.
    health_path: str = ""
    # The modules the source requires but the manifest does not declare.
    missing_dependencies: list[str] = Field(default_factory=list)
    # The directory of the repository that holds the application. It is
    # empty when the application sits at the root of the repository.
    app_root: str = ""
    # The other applications the repository holds. The plan deploys one
    # of them, and the others are named so a reviewer sees the choice.
    other_apps: list[str] = Field(default_factory=list)
    # The values the application reads from its environment before it
    # serves. They belong in a secret of the namespace.
    startup_values: list[str] = Field(default_factory=list)
    # The path a rate limiter is mounted on, when it covers the health
    # route. The probes come from the node, so they share its budget.
    health_limiter: str = ""
    # Where the port of the workload was read from: the start command,
    # the source or the default of the framework. The port of the start
    # command is the one that runs, so it wins.
    port_source: str = ""
    # The start command runs a tool of the project that is a development
    # dependency, so the image has to keep the development dependencies.
    runtime_needs_dev_dependencies: bool = False


class RepositoryRef(BaseModel):
    """Coordinates of the source repository that holds the application.

    The provider is stated by the caller and decides which connector
    reads the source. The address itself is parsed as well, so a team
    can submit the address of its own repository.
    """

    provider: Literal["bitbucket", "github", "local"] = "bitbucket"
    url: str
    branch: str = "main"


class ServiceConnectionRefs(BaseModel):
    """Names of the Azure DevOps service connections used by the pipeline."""

    source: str = ""
    registry: str = ""
    cluster: str = ""


class KeyVaultReference(BaseModel):
    """A value the application reads that lives in Azure Key Vault.

    The value never leaves the vault. The cluster syncs it with the Key
    Vault CSI driver, and the agent names the place of it and never holds
    the value itself.
    """

    # The name the application reads, the variable in its environment.
    name: str
    # The address of the vault, https://<vault>.vault.azure.net.
    vault_uri: str
    # The name of the secret inside the vault.
    secret_name: str
    # The version of the secret. Empty names the current one.
    version: str = ""
    # The key the synced secret carries. Empty takes the name of the value.
    object_alias: str = ""
    # The client id of the identity the driver reads the vault with.
    client_id: str = ""
    # The tenant of that identity.
    tenant_id: str = ""

    def alias(self) -> str:
        """Return the key the synced secret carries."""
        return self.object_alias or self.name

    def vault_name(self) -> str:
        """Return the name of the vault, without the address around it.

        The driver and the resource manager both name the vault by its
        name and not by its address, so the domain of the address is
        taken off.
        """
        host = (
            self.vault_uri.rstrip("/")
            .removeprefix("https://")
            .removeprefix("http://")
        )
        for suffix in (
            ".vault.azure.net",
            ".vault.azure.cn",
            ".vault.usgovcloudapi.net",
        ):
            if host.endswith(suffix):
                return host[: -len(suffix)]
        return host


class WorkloadIdentity(BaseModel):
    """The Azure identity the workload uses to read the vault.

    The identity is a name and a set of identifiers. It carries no
    secret: the credential of the agent stays in the environment and
    never reaches the plan, the audit trail or a log.
    """

    # The name of the user-assigned managed identity.
    identity_name: str = ""
    # The client id the pod names to the workload identity webhook.
    client_id: str = ""
    # The tenant of that identity.
    tenant_id: str = ""
    # The object id of the identity, the principal of the role.
    principal_id: str = ""
    # The full identifier of the identity in Azure.
    resource_id: str = ""
    # The service account of the namespace the pod runs as. The token
    # of the pod carries its name, and the federated credential accepts
    # that name and nothing else.
    service_account: str = ""
    namespace: str = ""
    # The issuer of the cluster the identity trusts.
    issuer: str = ""
    # The subject the token of the pod carries.
    subject: str = ""
    # The name of the federated credential.
    federated_credential: str = ""
    # The vaults the identity may read.
    vaults: list[str] = Field(default_factory=list)
    # When the identity was prepared.
    prepared_at: str = Field(default_factory=utc_now)


class DeploymentRequest(BaseModel):
    """Intake payload submitted through the portal or the CLI."""

    repository: RepositoryRef
    service_name: str
    container_port: int | None = None
    target: Literal["local", "cloud", "vm"] = "cloud"
    namespace: str = "default"
    image_repository: str = ""
    image_registry: str = ""
    target_environment: str = "dev"
    pipeline_name: str = ""
    pipeline_folder: str = "/\\"
    workspace_repository: RepositoryRef | None = None
    workspace_repository_type: Literal["azureReposGit", "bitbucket"] = "azureReposGit"
    service_connections: ServiceConnectionRefs = Field(default_factory=ServiceConnectionRefs)
    live_url_host: str = ""
    workspace_path: str = ""
    kubeconfig: str = ""
    context: str = ""
    # The values the operator declared and the detector could not read.
    # They are an input of the plan, so the same repository and the same
    # inputs generate the same artifacts.
    declared_values: list[str] = Field(default_factory=list)
    # Where a change in the source of the application lands: local,
    # remote or both. Empty means the configured target.
    repository_change_target: str = ""
    # The instructions the operator adds to the advisory step of this
    # deployment. They are an input of the plan, so the same repository
    # and the same inputs generate the same advice.
    extra_prompts: list[str] = Field(default_factory=list)
    # The values the application reads that live in Azure Key Vault. The
    # cluster syncs them, and the agent never holds them.
    key_vault_references: list[KeyVaultReference] = Field(default_factory=list)
    # The environment the deployment belongs to. It is empty for the
    # production environment, and it names the branch whose environment
    # this deployment is. It is an input of the plan, so the same
    # repository and the same inputs generate the same artifacts.
    environment: str = ""

    @property
    def workspace_folder(self) -> str:
        """Return the folder of this application in the workspace repository.

        Several teams share one workspace repository, so the artifacts of
        an application live in a folder of their own. The folder is the
        name of the service unless the caller states another one, for
        example when two teams use the same service name.
        """
        stated = _clean_path(self.workspace_path)
        if stated:
            return stated
        return _clean_path(self.service_name) or "application"


# The paths the agent writes into the workspace repository. A file of one
# of these paths that a plan does not hold is a leftover of an earlier
# publication.
GENERATED_FILES = (
    "Dockerfile",
    "azure-pipelines.yaml",
    ".dockerignore",
    "deploy-agent.nginx.conf",
)
GENERATED_DIRECTORIES = ("k8s/", "vm/")


def is_generated_path(relative: str) -> bool:
    """Whether the agent writes the file at that path."""
    if relative in GENERATED_FILES:
        return True
    return relative.startswith(GENERATED_DIRECTORIES)


class GeneratedArtifacts(BaseModel):
    """Infrastructure files produced for one deployment."""

    dockerfile: str = ""
    pipeline_yaml: str = ""
    manifests: dict[str, str] = Field(default_factory=dict)
    files: dict[str, str] = Field(default_factory=dict)

    def as_file_map(self) -> dict[str, str]:
        """Return every artifact keyed by its repository-relative path."""
        rendered = dict(self.files)
        if self.dockerfile:
            rendered["Dockerfile"] = self.dockerfile
        if self.pipeline_yaml:
            rendered["azure-pipelines.yaml"] = self.pipeline_yaml
        rendered.update(self.manifests)
        return rendered


class DeploymentPlan(BaseModel):
    """Reviewed but not yet executed deployment intent."""

    id: str
    request: DeploymentRequest
    stack: StackSpec
    artifacts: GeneratedArtifacts
    findings: list[str] = Field(default_factory=list)
    requires_approval: bool = True
    created_at: str = Field(default_factory=utc_now)
    # The tag of the image the plan deploys. The plan names it, so the
    # artifacts can be rendered again without changing the image that was
    # pushed.
    image_tag: str = ""
    # The commit the plan was built from. A branch name does not say which
    # code went out, so the hash and the subject of the commit are kept.
    commit_sha: str = ""
    commit_subject: str = ""
    # The values that live in Azure Key Vault. They are named, never held,
    # and the manifests carry the reference to them.
    key_vault_references: list[KeyVaultReference] = Field(default_factory=list)
    # The Azure identity the workload reads the vault with. It is empty
    # until the step that prepares it has run, and it names the objects
    # that the step created.
    workload_identity: WorkloadIdentity | None = None


class Finding(BaseModel):
    """A diagnosed problem in a deployed workload."""

    id: str
    signature: str
    severity: Literal["info", "warning", "error"] = "error"
    summary: str
    evidence: list[str] = Field(default_factory=list)
    proposed_actions: list[str] = Field(default_factory=list)
    status: Literal["open", "proposed", "approved", "applied", "dismissed"] = "open"
    # Where the change that fixes the finding lives. A finding that lives
    # in the repository proposes no change on the cluster, because none of
    # them would fix it.
    fix_scope: Literal["cluster", "repository"] = "cluster"


class Suggestion(BaseModel):
    """One step the agent recommends, with the reason and the confidence.

    The agent builds the list of the steps and the model only ranks it,
    so a step the agent does not know is never carried.
    """

    id: str
    title: str
    # What the step changes: the cluster, the secret of the startup
    # values, or the repository of the application.
    kind: Literal["cluster", "secret", "repository"] = "cluster"
    reason: str = ""
    confidence: Literal["high", "medium", "low"] = "low"
    # The action on the cluster, taken from the allowlist.
    action: str = ""
    # The command of a change in the repository. The agent never applies
    # it: the source of an application is not the agent's to change.
    command: str = ""
    # The keys the secret of the startup values needs.
    keys: list[str] = Field(default_factory=list)


class RemediationAction(BaseModel):
    """A cluster change the agent is willing to make after approval."""

    id: str
    kind: str
    description: str
    command: str
    dry_run_diff: str = ""
    risk: Literal["low", "medium", "high"] = "low"


# The states a deployment can be in. The agent writes them, the portal
# filters the history with them and the API publishes them, so the filter
# can never offer a state the agent does not write and can never miss one.
DEPLOYMENT_STATES = (
    ("planned", "planned"),
    ("running", "running"),
    ("pipeline_created", "the pipeline runs"),
    ("deployed", "deployed"),
    ("failed", "failed"),
    ("remediated", "remediated"),
)


class DeploymentJob(BaseModel):
    """Execution record for one deployment attempt."""

    id: str
    plan_id: str
    status: Literal[
        "planned", "running", "pipeline_created", "deployed", "failed", "remediated"
    ] = "planned"
    pipeline_id: int | None = None
    run_id: int | None = None
    build_id: int | None = None
    build_status: str = ""
    build_result: str = ""
    live_url: str = ""
    findings: list[Finding] = Field(default_factory=list)
    approved_by: str = ""
    approved_at: str = ""
    remediation: list[RemediationAction] = Field(default_factory=list)
    events: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now)
    updated_at: str = Field(default_factory=utc_now)
    extra: dict[str, Any] = Field(default_factory=dict)


class DeploymentRecord(BaseModel):
    """One deployment as the portal and the command line show it.

    The record is the history of the agent. It names what was deployed,
    where it went, who approved it and whether the address answered. It
    carries the inputs of the plan, so the deployment can be repeated
    with one click, and it carries no value of the application and no
    credential, so it can be written to disk and shown in a browser.
    """

    id: str
    plan_id: str = ""
    service: str = ""
    namespace: str = ""
    target: Literal["local", "cloud", "vm"] = "cloud"
    status: str = "planned"
    build_status: str = ""
    build_result: str = ""
    live_url: str = ""
    live_url_verified: bool = False
    repository: str = ""
    provider: str = ""
    branch: str = ""
    environment: str = ""
    approver: str = ""
    image: str = ""
    commit_sha: str = ""
    commit_subject: str = ""
    error: str = ""
    created_at: str = Field(default_factory=utc_now)
    updated_at: str = Field(default_factory=utc_now)
    duration_seconds: float = 0.0
    events: list[str] = Field(default_factory=list)
    findings: list[dict[str, Any]] = Field(default_factory=list)
    # The inputs of the plan. The deployment is repeated with them, so
    # they are named one by one and nothing else is carried.
    inputs: dict[str, Any] = Field(default_factory=dict)
