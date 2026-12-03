"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

# Bitbucket Cloud workspace that holds the application repositories and the
# deployment workspace repository. Override it with BITBUCKET_WORKSPACE.
DEFAULT_BITBUCKET_WORKSPACE = "oumacavin"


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
        org = env.get("AZURE_DEVOPS_ORG", "").strip()
        project = env.get("AZURE_DEVOPS_PROJECT", "").strip()
        pat = env.get("AZURE_DEVOPS_PAT", "").strip()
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
        workspace = env.get("BITBUCKET_WORKSPACE", DEFAULT_BITBUCKET_WORKSPACE).strip()
        repository = env.get("BITBUCKET_REPOSITORY", "").strip()
        username = env.get("BITBUCKET_USERNAME", "").strip()
        app_password = env.get("BITBUCKET_APP_PASSWORD", "").strip()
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
            context=env.get("KUBECONFIG_CONTEXT", ""),
            kubeconfig=env.get("KUBECONFIG") or None,
            namespace=env.get("KUBERNETES_NAMESPACE", "default"),
        )

        llm = LLMSettings(
            provider=env.get("LLM_PROVIDER", "disabled").lower(),
            api_key=env.get("LLM_API_KEY", ""),
            model=env.get("LLM_MODEL", ""),
            base_url=env.get("LLM_BASE_URL", ""),
        )

        return cls(
            azure_devops=azure_devops,
            bitbucket=bitbucket,
            kubernetes=kubernetes,
            llm=llm,
            dry_run=env.get("DEPLOY_AGENT_DRY_RUN", "").lower() in {"1", "true", "yes"},
        )
