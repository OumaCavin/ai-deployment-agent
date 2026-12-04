"""Domain models shared across the agent."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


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


class DeploymentRequest(BaseModel):
    """Intake payload submitted through the portal or the CLI."""

    repository: RepositoryRef
    service_name: str
    container_port: int | None = None
    target: Literal["local", "cloud"] = "cloud"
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


class Finding(BaseModel):
    """A diagnosed problem in a deployed workload."""

    id: str
    signature: str
    severity: Literal["info", "warning", "error"] = "error"
    summary: str
    evidence: list[str] = Field(default_factory=list)
    proposed_actions: list[str] = Field(default_factory=list)
    status: Literal["open", "proposed", "approved", "applied", "dismissed"] = "open"


class RemediationAction(BaseModel):
    """A cluster change the agent is willing to make after approval."""

    id: str
    kind: str
    description: str
    command: str
    dry_run_diff: str = ""
    risk: Literal["low", "medium", "high"] = "low"


class DeploymentJob(BaseModel):
    """Execution record for one deployment attempt."""

    id: str
    plan_id: str
    status: Literal[
        "planned", "approved", "pipeline_created", "running", "deployed", "failed", "remediated"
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
