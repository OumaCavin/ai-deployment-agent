"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping

# Bitbucket Cloud workspace that holds the application repositories and the
# deployment workspace repository. Override it with BITBUCKET_WORKSPACE.
DEFAULT_BITBUCKET_WORKSPACE = "oumacavin"

# The values that the example environment file ships with. A configuration that
# was copied from the example is not a configuration, so these are treated as
# absent rather than sent to a cluster or a registry.
PLACEHOLDER_VALUES = frozenset(
    {
        "your-organization",
        "your-project",
        "your-personal-access-token",
        "your-api-token",
        "your-context",
        "your-atlassian-account-email",
        "your-email-address",
        "your-model",
        "your-registry",
        "your-resource.openai.azure.com",
        "your-namespace",
        "/path/to/kubeconfig",
        "change-me",
        "changeme",
        "placeholder",
        "example",
    }
)


# The environment variables the agent reads. A placeholder among them is
# removed from the environment, so a child process never inherits a path
# or a name that does not exist.
CONFIGURATION_KEYS = (
    "AZURE_DEVOPS_ORG",
    "AZURE_DEVOPS_PROJECT",
    "AZURE_DEVOPS_PAT",
    "AZURE_DEVOPS_API_VERSION",
    "AZURE_DEVOPS_BASE_URL",
    "AZURE_TENANT_ID",
    "AZURE_CLIENT_ID",
    "AZURE_CLIENT_SECRET",
    "AZURE_SUBSCRIPTION_ID",
    "AZURE_RESOURCE_GROUP",
    "AZURE_CLUSTER_NAME",
    "AZURE_IDENTITY_NAME",
    "BITBUCKET_WORKSPACE",
    "BITBUCKET_REPOSITORY",
    "BITBUCKET_USERNAME",
    "BITBUCKET_APP_PASSWORD",
    "BITBUCKET_AUTH",
    "BITBUCKET_BASE_URL",
    "BITBUCKET_EMAIL",
    "AZURE_CONTAINER_REGISTRY_USERNAME",
    "AZURE_CONTAINER_REGISTRY_PASSWORD",
    "KUBECONFIG",
    "KUBECONFIG_CONTEXT",
    "KUBERNETES_NAMESPACE",
    "DEPLOY_AGENT_LOCAL_CLUSTER",
    "DEPLOY_AGENT_LOCAL_CONTEXT",
    "DEPLOY_AGENT_LOCAL_KUBECONFIG",
    "DEPLOY_AGENT_LOCAL_NAMESPACE",
    "DEPLOY_AGENT_LOCAL_REGISTRY",
    "DEPLOY_AGENT_LOCAL_PORT",
    "DEPLOY_AGENT_LOCAL_SOURCE_CONNECTION",
    "DEPLOY_AGENT_LOCAL_REGISTRY_CONNECTION",
    "DEPLOY_AGENT_LOCAL_CLUSTER_CONNECTION",
    "DEPLOY_AGENT_CLOUD_SOURCE_CONNECTION",
    "DEPLOY_AGENT_CLOUD_REGISTRY_CONNECTION",
    "DEPLOY_AGENT_CLOUD_CLUSTER_CONNECTION",
    "DEPLOY_AGENT_CLOUD_CONTEXT",
    "DEPLOY_AGENT_CLOUD_KUBECONFIG",
    "DEPLOY_AGENT_CLOUD_NAMESPACE",
    "DEPLOY_AGENT_VM_HOST",
    "DEPLOY_AGENT_VM_USER",
    "DEPLOY_AGENT_VM_PORT",
    "DEPLOY_AGENT_VM_IDENTITY_FILE",
    "DEPLOY_AGENT_VM_DIRECTORY",
    "DEPLOY_AGENT_VM_RUNTIME",
    "DEPLOY_AGENT_VM_APP_PORT",
    "DEPLOY_AGENT_VM_REGISTRY",
    "LLM_PROVIDER",
    "LLM_API_KEY",
    "LLM_MODEL",
    "LLM_BASE_URL",
    "LLM_API_VERSION",
    "LLM_DEPLOYMENT",
    "AZURE_OPENAI_API_BASE",
    "AZURE_OPENAI_API_KEY",
    "AZURE_OPENAI_API_VERSION",
    "AZURE_OPENAI_DEPLOYMENT_NAME",
    "CHAT_ENDPOINT",
    "CHAT_KEY",
    "CHAT_DEPLOYMENT",
    "CHAT_MODEL",
    "CHAT_VERSION",
    "AZURE_APP_CONFIG_CONNECTION_STRING",
    "AZURE_APP_CONFIG_LABEL",
    "AZURE_APP_CONFIG_API_VERSION",
    "ENVIRONMENT",
    "DEPLOY_AGENT_ENVIRONMENT",
    "DEPLOY_AGENT_PORTAL_TOKEN",
    "DEPLOY_AGENT_DRY_RUN",
    "DEPLOY_AGENT_DEPLOYMENT_LEDGER",
    "DEPLOY_AGENT_AUDIT_LOG",
)


def read_value(env: Mapping[str, str], key: str, default: str = "") -> str:
    """Read one configuration value from the environment.

    The value of the example file is treated as absent, so an untouched
    example never becomes a context name or a token in a request.
    """
    raw = str(env.get(key, default) or "").strip()
    if raw.lower() in PLACEHOLDER_VALUES:
        return ""
    return raw


def file_path(env: Mapping[str, str], key: str, default: str) -> str:
    """Return the path of a file of the agent.

    The mapping of the caller wins over the process environment, and the
    process environment wins over the default, so a run can move the files
    of the agent out of the working tree without touching the code.
    """
    value = read_value(env, key, "")
    if value:
        return value
    return os.environ.get(key, default) or default


def first_value(env: Mapping[str, str], *keys: str) -> str:
    """Return the first value that is present among the keys.

    The same resource is often described by more than one set of names, so
    the agent accepts the generic ones and the Azure OpenAI ones.
    """
    for key in keys:
        value = read_value(env, key)
        if value:
            return value
    return ""


def llm_settings(env: Mapping[str, str]) -> LLMSettings:
    """Build the settings of the optional advisory language model.

    The agent talks to a chat completion endpoint that speaks the OpenAI
    protocol. Azure OpenAI serves the same protocol with the deployment in
    the path and the api version in the query, so the variables that already
    describe an Azure OpenAI resource are read as they are. The provider is
    taken from LLM_PROVIDER when it is set, and detected from the endpoint
    otherwise.
    """
    api_key = first_value(env, "LLM_API_KEY", "AZURE_OPENAI_API_KEY", "CHAT_KEY")
    base_url = first_value(env, "LLM_BASE_URL", "AZURE_OPENAI_API_BASE", "CHAT_ENDPOINT")
    deployment = first_value(
        env, "LLM_DEPLOYMENT", "AZURE_OPENAI_DEPLOYMENT_NAME", "CHAT_DEPLOYMENT"
    )
    model = first_value(env, "LLM_MODEL") or deployment or first_value(env, "CHAT_MODEL")
    api_version = first_value(
        env, "LLM_API_VERSION", "AZURE_OPENAI_API_VERSION", "CHAT_VERSION"
    )

    provider = read_value(env, "LLM_PROVIDER", "").lower()
    if not provider:
        provider = _detect_llm_provider(base_url, api_key)
    settings = LLMSettings(
        provider=provider,
        api_key=api_key,
        model=model,
        base_url=base_url,
        api_version=api_version,
        deployment=deployment,
    )
    settings.validate()
    return settings


def _detect_llm_provider(base_url: str, api_key: str) -> str:
    """Return the provider the endpoint describes.

    Every provider speaks its own protocol, so an operator who sets only
    the endpoint and the key gets the right one. An endpoint that names no
    provider and a key that reads like an OpenAI key is an OpenAI
    endpoint, and a machine with neither has the model switched off.
    """
    address = (base_url or "").lower()
    if "azure" in address:
        return "azure"
    if "anthropic" in address:
        return "anthropic"
    if "generativelanguage.googleapis.com" in address or "gemini" in address:
        return "gemini"
    if "ollama" in address or "11434" in address:
        return "ollama"
    if api_key:
        return "openai"
    return "disabled"


def _port_value(env: Mapping[str, str], key: str = "", default: int = 8080) -> int:
    """Return a port from the environment, or the default.

    A value that is not a number, or a port outside the range a
    connection accepts, is ignored: the default keeps the agent
    working rather than failing on a typo.
    """
    raw = read_value(env, key or "DEPLOY_AGENT_LOCAL_PORT")
    try:
        port = int(raw)
    except ValueError:
        return default
    return port if 1 <= port <= 65535 else default


@dataclass(frozen=True)
class AzureDevOpsSettings:
    """Connection settings for the Azure DevOps organization and project.

    The project is optional because the organization can be inspected, and a
    project can be created, before one exists.
    """

    organization: str
    project: str = ""
    pat: str = ""
    api_version: str = "7.1"
    base_url: str = "https://dev.azure.com"


@dataclass(frozen=True)
class AzureIdentitySettings:
    """Coordinates and credential of the Azure Resource Manager.

    The credential of the agent reads and writes Azure resources: it
    creates the identity of the workload, the federated credential that
    trusts the cluster and the role that lets the identity read the
    vault. It is read from the environment and it never reaches a plan,
    an artifact, the audit trail or a log.
    """

    tenant_id: str
    client_id: str
    client_secret: str
    subscription_id: str
    # The group and the cluster of the AKS the workload runs on. The
    # federated credential trusts the issuer of that cluster.
    resource_group: str = ""
    cluster_name: str = ""
    # The name of the managed identity. Empty names it after the service.
    identity_name: str = ""
    base_url: str = "https://management.azure.com"
    login_url: str = "https://login.microsoftonline.com"


@dataclass(frozen=True)
class BitbucketSettings:
    """Credentials for reading and creating Bitbucket Cloud repositories.

    An Atlassian API token is sent as a bearer token, which is the documented
    form for the Bitbucket REST API. App passwords use HTTP basic
    authentication, so the style is stated explicitly instead of guessed.
    """

    workspace: str
    repository: str
    username: str = ""
    app_password: str = ""
    base_url: str = "https://api.bitbucket.org/2.0"
    auth_style: str = "bearer"


@dataclass(frozen=True)
class KubernetesSettings:
    """Target cluster coordinates."""

    context: str = ""
    kubeconfig: str | None = None
    namespace: str = "default"


@dataclass(frozen=True)
class VMSettings:
    """Configuration of the virtual machine path.

    The agent reaches the machine over SSH and runs the container there.
    The credential is the private key of the operator, which stays
    outside the repository: only the path of the key is configured, so
    no secret ever reaches a command line.
    """

    host: str = ""
    user: str = ""
    port: int = 22
    identity_file: str = ""
    directory: str = "/opt/deploy-agent"
    runtime: str = "docker"
    app_port: int = 8080
    registry: str = ""


@dataclass(frozen=True)
class LocalSettings:
    """Configuration of the local path: a kind cluster and a registry.

    The local path runs on the machine of the operator. It never reads the
    organization, the project or the service connections of the cloud path,
    so a local deployment cannot be influenced by a cloud configuration and
    the other way round.
    """

    cluster: str = "kind-deploy-agent"
    context: str = ""
    kubeconfig: str | None = None
    namespace: str = "apps"
    registry: str = ""
    port: int = 8080
    source_connection: str = "bitbucket-cloud"
    registry_connection: str = "local-registry"
    cluster_connection: str = "kubernetes-service-connection"

    def cluster_settings(self) -> KubernetesSettings:
        """Return the coordinates of the local cluster."""
        return KubernetesSettings(
            context=self.context,
            kubeconfig=self.kubeconfig,
            namespace=self.namespace,
        )


@dataclass(frozen=True)
class NgrokSettings:
    """The public address of a local workload.

    An ngrok tunnel carries the port of the local path to the internet.
    The agent reads the address ngrok publishes and hands it over when the
    application answers on it. The authtoken of ngrok is never read here.
    """

    api_port: int = 4040


@dataclass(frozen=True)
class CloudSettings:
    """Configuration of the Azure DevOps path.

    The cloud path creates a pipeline, so it needs the organization, the
    project and the names of the service connections. Its cluster is the
    one the pipeline deploys to, which is not the cluster of the local
    path.
    """

    source_connection: str = "bitbucket-cloud"
    registry_connection: str = "acr-service-connection"
    cluster_connection: str = "kubernetes-service-connection"
    context: str = ""
    kubeconfig: str | None = None
    namespace: str = "default"

    def cluster_settings(self) -> KubernetesSettings:
        """Return the coordinates of the cloud cluster."""
        return KubernetesSettings(
            context=self.context,
            kubeconfig=self.kubeconfig,
            namespace=self.namespace,
        )


# The language model providers the agent can call. Each one speaks its own
# protocol, so the agent implements the request of every name in this list
# and refuses a name it does not know.
LLM_PROVIDERS = ("azure", "openai", "anthropic", "gemini", "ollama", "disabled")


@dataclass(frozen=True)
class LLMSettings:
    """Optional language-model provider used for advisory steps only."""

    provider: str = "disabled"
    api_key: str = ""
    model: str = ""
    base_url: str = ""
    api_version: str = ""
    deployment: str = ""

    def validate(self) -> None:
        """Refuse a provider the agent cannot call.

        Every provider speaks its own protocol, so a name the agent does
        not implement is a configuration nobody can act on.
        """
        from .errors import ConfigurationError

        if self.provider not in LLM_PROVIDERS:
            raise ConfigurationError(
                f"the language model provider is {self.provider!r}",
                hint=(
                    "Set LLM_PROVIDER to one of: "
                    + ", ".join(LLM_PROVIDERS)
                    + "."
                ),
            )


@dataclass(frozen=True)
class RepositorySettings:
    """Where a change in the source of an application lands.

    A step that changes the repository runs in a checkout of the source
    and never in a cluster: the cluster runs the image, and the image is
    built from the source. The change lands in a working copy on the
    machine of the operator, in a branch of the remote repository, or in
    both, and the operator chooses.
    """

    # local, remote or both.
    change_target: str = "local"
    # The local working copy is available.
    local_enabled: bool = True
    # A change that has no diff is not published.
    require_diff_review: bool = True
    # A branch of the remote repository is available.
    remote_enabled: bool = False
    # The provider that holds the repository.
    remote_provider: str = "bitbucket"
    # The prefix of the branch the agent pushes.
    branch_prefix: str = "agent/"
    # The image is built again from the working copy.
    rebuild_image: bool = True
    # The deployment waits for the name of the person who accepted it.
    require_approval: bool = True
    # Where the checkout the agent changes is kept.
    work_dir: str = ""
    # The name of the folder of the checkout inside the folder of the plan.
    source_dir: str = "source"

    def validate(self) -> None:
        """Refuse a target the enabled modes do not allow.

        The target names where the change lands, and the modes name
        where it may land. A target that is not enabled is a
        configuration nobody can act on.
        """
        from .errors import ConfigurationError

        if self.change_target not in {"local", "remote", "both"}:
            raise ConfigurationError(
                f"the repository change target is {self.change_target!r}",
                hint=(
                    "Set DEPLOY_AGENT_REPOSITORY_CHANGE_TARGET to local, remote or"
                    " both."
                ),
            )
        if self.change_target in {"local", "both"} and not self.local_enabled:
            raise ConfigurationError(
                "the repository change target needs the local working copy",
                hint=(
                    "Set DEPLOY_AGENT_REPOSITORY_LOCAL_ENABLED to true, or choose"
                    " another change target."
                ),
            )
        if self.change_target in {"remote", "both"} and not self.remote_enabled:
            raise ConfigurationError(
                "the repository change target needs the remote branch",
                hint=(
                    "Set DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED to true, or choose"
                    " another change target."
                ),
            )
        if self.change_target == "both" and not (
            self.local_enabled and self.remote_enabled
        ):
            raise ConfigurationError(
                "the target both needs the local working copy and the remote branch",
                hint=(
                    "Set DEPLOY_AGENT_REPOSITORY_LOCAL_ENABLED and"
                    " DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED to true."
                ),
            )
        if self.remote_provider not in {"github", "bitbucket"}:
            raise ConfigurationError(
                f"the remote provider is {self.remote_provider!r}",
                hint="Set DEPLOY_AGENT_REPOSITORY_REMOTE_PROVIDER to github or bitbucket.",
            )
        if not self.require_approval:
            raise ConfigurationError(
                "the approval of a deployment cannot be turned off",
                hint=(
                    "Every deployment waits for the name of the person who accepted"
                    " it. Set DEPLOY_AGENT_REPOSITORY_REQUIRE_APPROVAL to true."
                ),
            )


def repository_settings(env: Mapping[str, str]) -> RepositorySettings:
    """Read where a change in the source of an application lands."""
    settings = RepositorySettings(
        change_target=(
            read_value(env, "DEPLOY_AGENT_REPOSITORY_CHANGE_TARGET") or "local"
        ).lower(),
        local_enabled=read_value(
            env, "DEPLOY_AGENT_REPOSITORY_LOCAL_ENABLED", "true"
        ).lower()
        in {"1", "true", "yes"},
        require_diff_review=read_value(
            env, "DEPLOY_AGENT_REPOSITORY_REQUIRE_DIFF_REVIEW", "true"
        ).lower()
        in {"1", "true", "yes"},
        remote_enabled=read_value(
            env, "DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED", "false"
        ).lower()
        in {"1", "true", "yes"},
        remote_provider=(
            read_value(env, "DEPLOY_AGENT_REPOSITORY_REMOTE_PROVIDER") or "bitbucket"
        ).lower(),
        branch_prefix=read_value(env, "DEPLOY_AGENT_REPOSITORY_BRANCH_PREFIX")
        or "agent/",
        source_dir=(
            read_value(env, "DEPLOY_AGENT_REPOSITORY_SOURCE_DIR") or "source"
        ),
        rebuild_image=read_value(
            env, "DEPLOY_AGENT_REPOSITORY_REBUILD_IMAGE", "true"
        ).lower()
        in {"1", "true", "yes"},
        require_approval=read_value(
            env, "DEPLOY_AGENT_REPOSITORY_REQUIRE_APPROVAL", "true"
        ).lower()
        in {"1", "true", "yes"},
        work_dir=read_value(env, "DEPLOY_AGENT_WORK_DIR"),
    )
    settings.validate()
    return settings


@dataclass(frozen=True)
class Settings:
    """Aggregate settings for the agent process."""

    azure_devops: AzureDevOpsSettings | None = None
    azure_identity: AzureIdentitySettings | None = None
    bitbucket: BitbucketSettings | None = None
    local: LocalSettings = LocalSettings()
    cloud: CloudSettings = CloudSettings()
    ngrok: NgrokSettings = NgrokSettings()
    vm: VMSettings = VMSettings()
    llm: LLMSettings = LLMSettings()
    repository: RepositorySettings = RepositorySettings()
    dry_run: bool = False
    target_environment: str = "dev"
    portal_token: str = ""
    # The file that holds the deployments of the agent. The history
    # survives the process that ran the deployment.
    deployment_ledger: str = field(
        default_factory=lambda: os.environ.get(
            "DEPLOY_AGENT_DEPLOYMENT_LEDGER", "state/deployments.jsonl"
        )
    )
    # The file that holds the trail of the decisions of the agent: the
    # approvals, the calls of the model and the remediation. The trail
    # is written next to the history of the deployments.
    audit_log: str = field(
        default_factory=lambda: os.environ.get("DEPLOY_AGENT_AUDIT_LOG", "audit/agent.log")
    )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        """Build settings from environment variables.

        Secrets are read from the environment only. They are never persisted in
        generated artifacts and never written to the audit log. The command line
        and the portal load a local environment file before calling this, so a
        value can come from the shell or from a `.env` file next to the command.
        """
        env = env if env is not None else os.environ

        azure_devops = None
        org = read_value(env, "AZURE_DEVOPS_ORG")
        project = read_value(env, "AZURE_DEVOPS_PROJECT")
        pat = read_value(env, "AZURE_DEVOPS_PAT")
        if org and pat:
            azure_devops = AzureDevOpsSettings(
                organization=org,
                project=project,
                pat=pat,
                api_version=env.get("AZURE_DEVOPS_API_VERSION", "7.1"),
                base_url=env.get("AZURE_DEVOPS_BASE_URL", "https://dev.azure.com").rstrip("/"),
            )

        # The credential of the agent that reads and writes Azure
        # resources. It is separate from the Azure DevOps token, because
        # the two guard two different doors.
        azure_identity = None
        tenant = read_value(env, "AZURE_TENANT_ID")
        client = read_value(env, "AZURE_CLIENT_ID")
        secret = read_value(env, "AZURE_CLIENT_SECRET")
        subscription = read_value(env, "AZURE_SUBSCRIPTION_ID")
        if tenant and client and secret and subscription:
            azure_identity = AzureIdentitySettings(
                tenant_id=tenant,
                client_id=client,
                client_secret=secret,
                subscription_id=subscription,
                resource_group=read_value(env, "AZURE_RESOURCE_GROUP"),
                cluster_name=read_value(env, "AZURE_CLUSTER_NAME"),
                identity_name=read_value(env, "AZURE_IDENTITY_NAME"),
            )

        # A Bitbucket client is built as soon as any Bitbucket signal is
        # present. The repository slug is optional because the caller states
        # the target repository explicitly; the credential is what the agent
        # actually needs, so a token alone is enough to be configured.
        bitbucket = None
        workspace = read_value(env, "BITBUCKET_WORKSPACE", DEFAULT_BITBUCKET_WORKSPACE)
        repository = read_value(env, "BITBUCKET_REPOSITORY")
        username = read_value(env, "BITBUCKET_USERNAME")
        app_password = read_value(env, "BITBUCKET_APP_PASSWORD")
        if app_password or username or repository:
            bitbucket = BitbucketSettings(
                workspace=workspace,
                repository=repository,
                username=username,
                app_password=app_password,
                base_url=env.get("BITBUCKET_BASE_URL", "https://api.bitbucket.org/2.0").rstrip("/"),
                auth_style=env.get("BITBUCKET_AUTH", "bearer").lower(),
            )

        # The local path and the cloud path carry their own coordinates.
        # The generic names belong to the local path, because that is where
        # they were used before the paths were separated, and the cloud
        # path has to name its own cluster.
        local = LocalSettings(
            cluster=first_value(env, "DEPLOY_AGENT_LOCAL_CLUSTER") or "kind-deploy-agent",
            context=first_value(env, "DEPLOY_AGENT_LOCAL_CONTEXT", "KUBECONFIG_CONTEXT"),
            kubeconfig=first_value(env, "DEPLOY_AGENT_LOCAL_KUBECONFIG", "KUBECONFIG") or None,
            namespace=first_value(env, "DEPLOY_AGENT_LOCAL_NAMESPACE", "KUBERNETES_NAMESPACE")
            or "apps",
            registry=first_value(env, "DEPLOY_AGENT_LOCAL_REGISTRY"),
            port=_port_value(env),
            source_connection=first_value(env, "DEPLOY_AGENT_LOCAL_SOURCE_CONNECTION")
            or "bitbucket-cloud",
            registry_connection=first_value(env, "DEPLOY_AGENT_LOCAL_REGISTRY_CONNECTION")
            or "local-registry",
            cluster_connection=first_value(env, "DEPLOY_AGENT_LOCAL_CLUSTER_CONNECTION")
            or "kubernetes-service-connection",
        )
        cloud = CloudSettings(
            source_connection=first_value(env, "DEPLOY_AGENT_CLOUD_SOURCE_CONNECTION")
            or "bitbucket-cloud",
            registry_connection=first_value(env, "DEPLOY_AGENT_CLOUD_REGISTRY_CONNECTION")
            or "acr-service-connection",
            cluster_connection=first_value(env, "DEPLOY_AGENT_CLOUD_CLUSTER_CONNECTION")
            or "kubernetes-service-connection",
            context=read_value(env, "DEPLOY_AGENT_CLOUD_CONTEXT"),
            kubeconfig=read_value(env, "DEPLOY_AGENT_CLOUD_KUBECONFIG") or None,
            namespace=read_value(env, "DEPLOY_AGENT_CLOUD_NAMESPACE", "default") or "default",
        )

        # The virtual machine path runs the container on a machine that
        # the agent reaches over SSH. It carries its own coordinates and
        # never reads the configuration of the other paths.
        vm = VMSettings(
            host=read_value(env, "DEPLOY_AGENT_VM_HOST"),
            user=read_value(env, "DEPLOY_AGENT_VM_USER"),
            port=_port_value(env, "DEPLOY_AGENT_VM_PORT", 22),
            identity_file=read_value(env, "DEPLOY_AGENT_VM_IDENTITY_FILE"),
            directory=
            read_value(env, "DEPLOY_AGENT_VM_DIRECTORY") or "/opt/deploy-agent",
            runtime=read_value(env, "DEPLOY_AGENT_VM_RUNTIME") or "docker",
            app_port=_port_value(env, "DEPLOY_AGENT_VM_APP_PORT", 8080),
            registry=read_value(env, "DEPLOY_AGENT_VM_REGISTRY"),
        )

        llm = llm_settings(env)
        repository = repository_settings(env)

        # The tunnel of ngrok is opened on the machine of the operator, and
        # the agent only reads the address it publishes.
        ngrok = NgrokSettings(
            api_port=_port_value(env, "DEPLOY_AGENT_NGROK_API_PORT", 4040),
        )

        return cls(
            azure_devops=azure_devops,
            azure_identity=azure_identity,
            bitbucket=bitbucket,
            local=local,
            cloud=cloud,
            ngrok=ngrok,
            vm=vm,
            llm=llm,
            repository=repository,
            dry_run=env.get("DEPLOY_AGENT_DRY_RUN", "").lower() in {"1", "true", "yes"},
            target_environment=(
                first_value(env, "DEPLOY_AGENT_ENVIRONMENT", "ENVIRONMENT") or "dev"
            ),
            portal_token=read_value(env, "DEPLOY_AGENT_PORTAL_TOKEN"),
            deployment_ledger=file_path(
                env, "DEPLOY_AGENT_DEPLOYMENT_LEDGER", "state/deployments.jsonl"
            ),
            audit_log=file_path(env, "DEPLOY_AGENT_AUDIT_LOG", "audit/agent.log"),
        )
