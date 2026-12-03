"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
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
    "LLM_PROVIDER",
    "LLM_API_KEY",
    "LLM_MODEL",
    "LLM_BASE_URL",
    "DEPLOY_AGENT_DRY_RUN",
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
class LLMSettings:
    """Optional language-model provider used for advisory steps only."""

    provider: str = "disabled"
    api_key: str = ""
    model: str = ""
    base_url: str = ""


@dataclass(frozen=True)
class Settings:
    """Aggregate settings for the agent process."""

    azure_devops: AzureDevOpsSettings | None = None
    bitbucket: BitbucketSettings | None = None
    kubernetes: KubernetesSettings = KubernetesSettings()
    llm: LLMSettings = LLMSettings()
    dry_run: bool = False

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

        kubernetes = KubernetesSettings(
            context=read_value(env, "KUBECONFIG_CONTEXT"),
            kubeconfig=read_value(env, "KUBECONFIG") or None,
            namespace=read_value(env, "KUBERNETES_NAMESPACE", "default") or "default",
        )

        llm = LLMSettings(
            provider=read_value(env, "LLM_PROVIDER", "disabled").lower() or "disabled",
            api_key=read_value(env, "LLM_API_KEY"),
            model=read_value(env, "LLM_MODEL"),
            base_url=read_value(env, "LLM_BASE_URL"),
        )

        return cls(
            azure_devops=azure_devops,
            bitbucket=bitbucket,
            kubernetes=kubernetes,
            llm=llm,
            dry_run=env.get("DEPLOY_AGENT_DRY_RUN", "").lower() in {"1", "true", "yes"},
        )
