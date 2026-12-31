"""HTTP portal for the deployment agent.

The portal exposes a small, explicit surface: build a plan, publish it,
execute it under an approval, observe the workload, and approve a remediation.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import hashlib
import hmac
import logging
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .appconfig import load_app_configuration
from .config import Settings
from .envfile import find_env_file, load_env_file, sanitize_environment
from .errors import ConfigurationError
from .generators import startup_secret_name
from .integrations.azure_identity import AzureIdentityError
from .integrations.kubernetes import KubernetesError
from .models import (
    DEPLOYMENT_STATES,
    DeploymentJob,
    DeploymentRequest,
    utc_now,
)
from .orchestrator import DeploymentAgent
from . import prompts
from .repositories import (
    RepositoryAccessError,
    parse_repository_url,
    service_name_from_url,
)
from .secrets import values_template
from .security import credential_values, redact
from .validation import check_namespace, check_service_name

PORTAL_DIR = Path(__file__).resolve().parent / "portal"


LOGGER = logging.getLogger("deploy_agent.portal")


def readable_failure(error: BaseException, action: str = "the request") -> str:
    """Return a reason the operator can act on.

    An unexpected failure is still a reason, and the operator has to read
    it to fix it. The name of the failure is kept, so its kind is known,
    and the text is redacted, so a credential never reaches the browser.
    """
    text = str(error).strip() or "the failure carried no message."
    reason = redact(text, credential_values())
    return (
        f"{action} failed: {type(error).__name__}: {reason} "
        "The detail is in the log of the portal."
    )


class AgentFailure(Exception):
    """A failure the operator can act on, with its reason packaged.

    The portal shows a failure as a package: the kind of it, the reason
    of it and what to do about it. The plain reason stays in the detail
    of the answer, so the command line and the older clients read it the
    way they always did.
    """

    def __init__(
        self,
        kind: str,
        title: str,
        reason: str,
        hint: str = "",
        detail: str = "",
        status_code: int = 400,
    ) -> None:
        super().__init__(reason)
        self.kind = kind
        self.title = title
        self.reason = reason
        self.hint = hint
        self.detail = detail
        self.status_code = status_code

    def body(self) -> dict[str, Any]:
        """Return the answer the portal shows."""
        return {
            "detail": self.reason,
            "error": {
                "kind": self.kind,
                "title": self.title,
                "reason": self.reason,
                "hint": self.hint,
                "detail": self.detail,
            },
        }


def error_package(
    kind: str,
    title: str,
    reason: str,
    hint: str = "",
    detail: str = "",
) -> dict[str, Any]:
    """Return the package of a failure, for an answer of any kind."""
    return {
        "kind": kind,
        "title": title,
        "reason": reason,
        "hint": hint,
        "detail": detail,
    }


class ApprovalPayload(BaseModel):
    """Approver identity for a state-changing action."""

    approver: str
    # The plan the deployment deploys. It is empty when the deployment
    # takes the plan of the page.
    plan_id: str = ""


class EnvironmentPayload(BaseModel):
    """The branch whose environment is built, and the credential that reads it.

    The credential reads the repository. It is never written to a plan,
    to a job record, to the ledger or to the audit log.
    """

    branch: str
    repository_token: str = ""


class RemediationPayload(BaseModel):
    """Selection of one remediation action and its approver."""

    action_id: str
    approver: str


class RepositoryStepPayload(BaseModel):
    """A step of the repository and the approver of the change.

    The approval of a change of the source is not the approval of the
    deployment, so it carries its own name.
    """

    step_id: str
    approver: str
    repository_token: str = ""


class RepositoryPublishPayload(BaseModel):
    """The approver of the publication of a change.

    The name is the one of the person who reviewed the diff of the
    change and accepted that it goes to a branch of the repository.
    """

    approver: str
    repository_token: str = ""


class PromptPayload(BaseModel):
    """An instruction the operator adds to the advisory step.

    The instruction belongs to one deployment, so it travels with the
    plan and reaches the model only where the model speaks about that
    deployment.
    """

    text: str


class SecretPayload(BaseModel):
    """The values the application reads, and the approver of the change.

    The values travel to the cluster and nowhere else. They are never
    written into the plan, the job record, the audit log or an artifact.
    """

    values: dict[str, str] = Field(default_factory=dict)
    approver: str


class AzureIdentityPayload(BaseModel):
    """The approver of the Azure identity of the workload.

    The approval of the identity is not the approval of the deployment,
    so it carries its own name.
    """

    approver: str


class PublishPayload(BaseModel):
    """Destination for the generated artifacts."""

    destination: str


class RepositoryPayload(BaseModel):
    """The address of a repository and the credential that may read it.

    The credential is used for the check and for nothing else. It is
    never written to a plan, to a job record or to the audit log.
    """

    url: str
    branch: str = ""
    provider: str = ""
    token: str = ""


class RepositoryInput(BaseModel):
    """The repository address of a plan.

    The provider may be left empty, and then it is read from the
    address, so a developer pastes the address of the repository and
    nothing else.
    """

    provider: str = "auto"
    url: str
    branch: str = ""


class PlanPayload(DeploymentRequest):
    """The plan request together with the optional repository credential.

    The credential reads the repository. It is not part of the plan, so
    a plan that is written to disk and reviewed by a person carries no
    secret.
    """

    repository: RepositoryInput
    repository_token: str = ""


def create_app(settings: Settings | None = None, agent: DeploymentAgent | None = None) -> FastAPI:
    """Build the FastAPI application."""
    if settings is None:
        load_env_file(find_env_file())
        load_app_configuration()
        sanitize_environment()
        settings = Settings.from_env()
    agent = agent or DeploymentAgent(settings)

    app = FastAPI(
        title="AI Deployment Agent",
        description="Zero-touch deployment from a repository to a Kubernetes cluster.",
        version="0.1.0",
    )
    app.state.settings = settings
    app.state.agent = agent
    app.state.plans = {}

    @app.exception_handler(AgentFailure)
    async def agent_failure(request: Request, error: AgentFailure) -> JSONResponse:
        """Answer a failure the operator can act on, as a package.

        The kind of the failure, the reason of it and what to do about
        it travel in the answer, so the portal can show them as they
        came instead of printing them.
        """
        return JSONResponse(status_code=error.status_code, content=error.body())

    @app.exception_handler(Exception)
    async def unhandled_failure(request: Request, error: Exception) -> JSONResponse:
        """Answer an unexpected failure in words.

        The default answer of the framework is a bare "Internal Server
        Error", and nobody can fix what nobody can read. The reason is
        redacted, so a credential never reaches the browser.
        """
        LOGGER.exception("the portal failed on %s", request.url.path)
        reason = readable_failure(error, "the request")
        return JSONResponse(
            status_code=500,
            content={
                "detail": reason,
                "error": error_package(
                    "unexpected",
                    "The agent met a failure it did not expect",
                    reason,
                    hint=(
                        "Read the log of the portal: it carries the detail of"
                        " the failure."
                    ),
                    detail=redact(str(error), credential_values()),
                ),
            },
        )

    token = settings.portal_token

    def require_token(authorization: str = Header(default="")) -> None:
        """Reject a request that does not carry the portal token.

        The token is optional. When it is not set the portal behaves as
        before, which is the right choice for a portal that only listens
        on the loopback interface.
        """
        if not token:
            return
        expected = f"Bearer {token}"
        if not hmac.compare_digest(authorization.strip(), expected):
            raise HTTPException(
                status_code=401, detail="the portal token is missing or wrong"
            )

    guard = [Depends(require_token)]

    @app.middleware("http")
    async def without_caching(request: Request, call_next):
        """Never hand a stale file to the browser.

        The portal is a developer tool that runs on the machine of the
        developer, so a pull and a restart must be enough to see the
        change. A browser that keeps the old script serves a portal that
        no longer matches the agent behind it.
        """
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static"):
            response.headers["Cache-Control"] = "no-store, max-age=0"
        return response

    if PORTAL_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=PORTAL_DIR), name="static")

    def _portal_version() -> str:
        """Return a token that changes when a file of the portal changes.

        A browser keeps the script it has seen, so a portal file is
        addressed with the token of its content. A pull and a restart
        then show the current portal, without a manual reload.
        """
        digest = hashlib.sha256()
        for name in ("app.js", "styles.css", "index.html"):
            path = PORTAL_DIR / name
            if path.is_file():
                digest.update(path.read_bytes())
        return digest.hexdigest()[:12]

    @app.get("/", include_in_schema=False)
    def index() -> HTMLResponse:
        page = (PORTAL_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(
            page.replace("{{version}}", _portal_version()),
            headers={"Cache-Control": "no-store, max-age=0"},
        )
    @app.get("/api/health")
    def health() -> dict:
        return {
            "status": "ok",
            "dry_run": settings.dry_run,
            "azure_devops_configured": agent.azure_devops_configured,
            "azure_identity_configured": agent.azure_identity_configured,
            "bitbucket_configured": agent.bitbucket_configured,
            "llm_available": agent.llm_available,
        }

    @app.get("/api/settings")
    def read_settings() -> dict:
        """Return the configuration the portal works with.

        The answer names what is enabled and nothing else: a credential
        is never part of it. The portal uses it to offer only the
        targets the agent can act on.
        """
        repository = settings.repository
        return {
            "repository": {
                "change_target": repository.change_target,
                "local_enabled": repository.local_enabled,
                "remote_enabled": repository.remote_enabled,
                "remote_provider": repository.remote_provider,
                "branch_prefix": repository.branch_prefix,
                "rebuild_image": repository.rebuild_image,
                "work_dir": repository.work_dir,
                "source_dir": repository.source_dir,
            },
            "dry_run": settings.dry_run,
            # The states a deployment can be in. The portal filters the
            # history with them, and the agent writes them, so the filter
            # cannot offer a state that never happens.
            "deployment_states": [
                {"value": value, "label": label} for value, label in DEPLOYMENT_STATES
            ],
            # The advisory model is named, and never its key.
            "model": {
                "provider": settings.llm.provider,
                "model": settings.llm.model,
                "deployment": settings.llm.deployment,
                "available": agent.llm_available,
            },
        }

    @app.get("/api/prompts", dependencies=guard)
    def list_prompts() -> dict:
        """Return the predefined prompts of the agent.

        The prompts are reviewed code, and the portal shows them, so a
        developer sees how the agent is told to answer before the agent
        answers.
        """
        return {"prompts": prompts.as_dict()}

    @app.post("/api/repositories/validate", dependencies=guard)
    def validate_repository(payload: RepositoryPayload) -> dict:
        """Check that a repository can be read, before a plan is generated.

        The answer names the provider, the repository and the branch it
        publishes, and it says whether the credential may read it. The
        credential is used for this check and for nothing else.
        """
        workspace = settings.bitbucket.workspace if settings.bitbucket else ""
        try:
            reference = parse_repository_url(payload.url, default_owner=workspace)
        except ValueError as error:
            return {
                "accessible": False,
                "provider": payload.provider,
                "repository": payload.url,
                "branch": payload.branch,
                "reason": str(error),
            }
        outcome = agent.check_repository(reference, payload.token, payload.branch)
        return {
            "accessible": outcome["accessible"],
            "provider": reference.provider,
            "owner": reference.owner,
            "repository": reference.repository,
            "branch": outcome["branch"],
            "reason": outcome["reason"],
        }

    @app.post("/api/plans", dependencies=guard)
    def create_plan(payload: PlanPayload) -> dict:
        workspace = settings.bitbucket.workspace if settings.bitbucket else ""
        provider = payload.repository.provider
        if provider not in {"bitbucket", "github", "local"}:
            try:
                provider = parse_repository_url(
                    payload.repository.url, default_owner=workspace
                ).provider
            except ValueError as error:
                # The address names no repository the agent may read, so
                # the answer says why instead of failing on the way.
                raise HTTPException(status_code=400, detail=str(error)) from error
        target = payload.target or "cloud"
        profile = settings.local if target == "local" else settings.cloud
        # The form may leave the name of the workload empty, and then the
        # name of the repository becomes the name, so a developer who
        # pastes an address and presses the button gets a plan.
        service_name = (payload.service_name or "").strip() or service_name_from_url(
            payload.repository.url
        )
        if target == "vm":
            namespace = payload.namespace or "default"
            registry = payload.image_registry or settings.vm.registry
        else:
            namespace = payload.namespace or profile.namespace
            registry = payload.image_registry or (
                settings.local.registry if target == "local" else ""
            )
        problems = check_service_name(service_name) + check_namespace(namespace)
        if problems:
            raise HTTPException(status_code=400, detail=problems[0])
        request = DeploymentRequest.model_validate(
            {
                **payload.model_dump(exclude={"repository_token", "repository"}),
                "repository": {
                    "provider": provider,
                    "url": payload.repository.url,
                    "branch": payload.repository.branch,
                },
                # A field the form leaves empty falls back to the profile of
                # the path, the same way the command line falls back, so a
                # plan built in the portal and a plan built on the command
                # line are the same plan.
                "namespace": namespace,
                "image_registry": registry,
                "service_name": service_name,
                # The machine path runs the container on a machine over
                # ssh, so it carries no pipeline, no kubeconfig and no
                # service connection.
                "workspace_repository": (
                    None if target == "vm" else payload.workspace_repository
                ),
                "kubeconfig": "" if target == "vm" else payload.kubeconfig,
                "context": "" if target == "vm" else payload.context,
                "service_connections": (
                    {}
                    if target == "vm"
                    else {
                        "source": payload.service_connections.source
                        or profile.source_connection,
                        "registry": payload.service_connections.registry
                        or profile.registry_connection,
                        "cluster": payload.service_connections.cluster
                        or profile.cluster_connection,
                    }
                ),
            }
        )
        try:
            plan = agent.plan(request, payload.repository_token)
        except RepositoryAccessError as error:
            # The repository could not be read, and the operator has to
            # fix the address, the branch or the credential. The reason
            # travels packaged, so the portal shows it instead of
            # printing a stack trace in the terminal.
            raise AgentFailure(
                "repository",
                "The repository could not be read",
                "the agent could not read the repository: " + str(error),
                hint=(
                    "Check the address of the repository, the branch it"
                    " publishes and the token of the repository. A private"
                    " repository needs a token with the read scope, and the"
                    " branch has to exist on the remote."
                ),
                detail=str(error),
            ) from error
        except ConfigurationError as error:
            raise AgentFailure(
                "configuration",
                "The agent is not configured for this",
                error.message,
                hint=error.hint,
                detail=error.message,
            ) from error
        except ValueError as error:
            raise AgentFailure(
                "validation",
                "The plan was refused",
                str(error),
                hint=(
                    "Fix the request in the form and generate the plan again."
                ),
                detail=str(error),
            ) from error
        agent.register_plan(plan)
        app.state.plans[plan.id] = plan
        return plan.model_dump()

    @app.post("/api/plans/{plan_id}/azure-identity", dependencies=guard)
    def prepare_plan_identity(plan_id: str, payload: AzureIdentityPayload) -> dict:
        """Create the Azure identity the workload reads the vault with.

        The managed identity, the federated credential that trusts the
        cluster and the role that lets the identity read the vault are
        written under the approval of the payload. The plan is rendered
        again, so the manifests name the identity.
        """
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        try:
            result = agent.prepare_workload_identity(plan, payload.approver)
        except PermissionError as error:
            raise AgentFailure(
                "approval",
                "The change was not approved",
                str(error),
                hint="Name the approver of the identity and try again.",
                status_code=403,
            ) from error
        except ConfigurationError as error:
            raise AgentFailure(
                "configuration",
                "The agent is not configured for this",
                error.message,
                hint=error.hint,
                detail=error.message,
            ) from error
        except ValueError as error:
            raise AgentFailure(
                "validation",
                "The identity was refused",
                str(error),
                hint=(
                    "Name the values that live in the vault in the fieldset of"
                    " the Key Vault, and generate the plan again."
                ),
                detail=str(error),
            ) from error
        except AzureIdentityError as error:
            raise AgentFailure(
                "azure",
                "Azure refused the request",
                str(error),
                hint=(
                    "Read the answer of Azure: it names the object it refused"
                    " and the reason. The step can run again, because every"
                    " object is written with a call that creates or reads."
                ),
                detail=str(error),
            ) from error
        app.state.plans[plan_id] = plan
        return result

    @app.post("/api/plans/{plan_id}/publish", dependencies=guard)
    def publish_plan(plan_id: str, payload: PublishPayload) -> dict:
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        destination = Path(payload.destination).expanduser().resolve()
        agent.publish(plan, destination)
        return {"plan_id": plan_id, "destination": str(destination)}

    @app.post("/api/plans/{plan_id}/suggestion", dependencies=guard)
    def suggest_steps(plan_id: str) -> dict:
        """Return the steps that would fix the open findings of a plan.

        The agent builds the steps and the model ranks them, so a step
        the agent does not know is never offered.
        """
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        suggestions = agent.suggestion(plan)
        return {"suggestions": [item.model_dump() for item in suggestions]}

    @app.get("/api/plans/{plan_id}/secret", dependencies=guard)
    def show_plan_secret(plan_id: str) -> dict:
        """Return the values the application reads and the secret that holds them.

        Only the names of the keys are read from the cluster. The values
        stay inside the cluster, so they are never sent to the browser.
        """
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        name = startup_secret_name(plan.request.service_name)
        # A value that lives in Azure Key Vault is synced by the driver, so
        # the operator does not supply it and the panel does not ask for it.
        referenced = [
            reference.name for reference in plan.key_vault_references
        ]
        required = [
            key for key in plan.stack.startup_values if key not in referenced
        ]
        present: list[str] = []
        reachable = True
        if required:
            try:
                bound = agent.bound_to_plan(plan)
            except RuntimeError:
                # The path of the plan has no cluster the agent may reach.
                # The values the application reads are still known, so
                # they are reported and the operator fills them in.
                bound = None
            if bound is not None:
                try:
                    keys = bound.kubernetes.secret_keys(plan.request.namespace, name)
                except (OSError, KubernetesError):
                    keys = None
                if keys is None:
                    # The cluster cannot be reached right now. The values
                    # the application reads are still known, so they are
                    # reported and the operator fills them in.
                    reachable = False
                else:
                    present = keys
        absent = [key for key in required if key not in present]
        return {
            "plan_id": plan.id,
            "secret": name,
            "namespace": plan.request.namespace,
            "required": required,
            "referenced": referenced,
            "present": present,
            "absent": absent,
            "reachable": reachable,
        }

    @app.get("/api/plans/{plan_id}/secret/template", dependencies=guard)
    def plan_secret_template(plan_id: str) -> dict:
        """Return a file the operator fills in with the values.

        The template names the values the application reads and holds no
        value, so it can be downloaded and handed to whoever fills it in.
        """
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        keys = list(plan.stack.startup_values)
        service = plan.request.service_name
        return {
            "plan_id": plan.id,
            "filename": (service or "application") + "-values.env",
            "keys": keys,
            "content": values_template(keys, service, plan.request.namespace),
        }

    @app.get("/api/plans/{plan_id}/repository-change", dependencies=guard)
    def repository_change(plan_id: str) -> dict:
        """Return where the changes of this deployment land and what they are.

        The change is read from the working copy of the application, so
        the reader sees the difference before it is used.
        """
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        root = agent.working_copy_path(plan)
        diff = agent.diff_of(root) if root.exists() else ""
        return {
            "plan_id": plan.id,
            "target": agent.change_target(plan),
            "root": str(root),
            "diff": diff,
            "changed": bool(diff),
            "branch_prefix": agent.settings.repository.branch_prefix,
            "remote_provider": agent.settings.repository.remote_provider,
        }

    @app.post("/api/plans/{plan_id}/repository-step", dependencies=guard)
    def run_repository_step(plan_id: str, payload: RepositoryStepPayload) -> dict:
        """Run a step of the repository in a checkout of the source.

        The command never runs in a cluster: it changes the source of
        the application, and the image is built from the source.
        """
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        try:
            result = agent.apply_repository_step(
                plan,
                payload.step_id,
                payload.approver,
                token=payload.repository_token,
            )
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except ConfigurationError as error:
            detail = error.message
            if error.hint:
                detail = f"{detail} {error.hint}"
            raise HTTPException(status_code=400, detail=detail) from error
        except RuntimeError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return result

    @app.post("/api/plans/{plan_id}/repository-step/publish", dependencies=guard)
    def publish_repository_step(
        plan_id: str, payload: RepositoryPublishPayload
    ) -> dict:
        """Push the change of the working copy to a branch of the repository."""
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        try:
            result = agent.publish_repository_change(
                plan, payload.approver, token=payload.repository_token
            )
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error
        except ConfigurationError as error:
            detail = error.message
            if error.hint:
                detail = f"{detail} {error.hint}"
            raise HTTPException(status_code=400, detail=detail) from error
        except RuntimeError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return result

    @app.post("/api/plans/{plan_id}/prompt", dependencies=guard)
    def add_prompt(plan_id: str, payload: PromptPayload) -> dict:
        """Add an instruction to the advisory step of this deployment.

        The instruction is an input of the plan, so it travels with it
        and the model reads it in every place the model speaks about this
        deployment. The predefined prompts are reviewed code and never
        change.
        """
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        text = (payload.text or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="the instruction is empty")
        plan.request.extra_prompts.append(text)
        # The trail records that an instruction was added and not what it
        # says: the text of an instruction belongs to the plan.
        agent.audit.record(
            "plan.prompt_added",
            plan_id=plan.id,
            instructions=len(plan.request.extra_prompts),
        )
        return {
            "plan_id": plan_id,
            "extra_prompts": list(plan.request.extra_prompts),
        }

    @app.post("/api/plans/{plan_id}/secret", dependencies=guard)
    def set_plan_secret(plan_id: str, payload: SecretPayload) -> dict:
        """Create the secret that holds the values the application reads.

        The values are used once and are never stored: they reach the
        namespace of the deployment and nowhere else.
        """
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        try:
            bound = agent.bound_to_plan(plan)
        except RuntimeError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        bound.register_plan(plan)
        try:
            result = bound.apply_secret(plan, payload.values, payload.approver)
        except PermissionError as error:
            raise AgentFailure(
                "approval",
                "The change was not approved",
                str(error),
                hint="Name the approver of the change and try again.",
                status_code=403,
            ) from error
        except ValueError as error:
            raise AgentFailure(
                "validation",
                "The secret was refused",
                str(error),
                hint="Fill the fields of the values and try again.",
                detail=str(error),
            ) from error
        except RuntimeError as error:
            raise AgentFailure(
                "configuration",
                "The agent is not configured for this",
                str(error),
                hint=(
                    "Check the credentials of the path of the plan, and run"
                    " 'deploy-agent doctor' to see what the agent found."
                ),
                detail=str(error),
            ) from error
        except Exception as error:
            # The failure names what happened, and the values the
            # operator supplied are taken out of it, so a value never
            # reaches the browser through an error.
            LOGGER.exception("the secret of the plan %s was not created", plan.id)
            reason = redact(
                readable_failure(error, "the secret"), list(payload.values.values())
            )
            raise AgentFailure(
                "unexpected",
                "The secret was not created",
                reason,
                hint="Read the log of the portal: it carries the detail of the failure.",
                detail=redact(str(error), list(payload.values.values())),
                status_code=500,
            ) from error
        return {
            "plan_id": plan.id,
            "secret": result["secret"],
            "namespace": result["namespace"],
            "keys": result["keys"],
            "absent": result["absent"],
            "declared": result["declared"],
            "restarted": result["restarted"],
            "output": result["output"][:400],
        }

    @app.post("/api/jobs", dependencies=guard)
    def create_job(payload: ApprovalPayload) -> dict:
        if not app.state.plans:
            raise HTTPException(status_code=400, detail="no plan available")
        if payload.plan_id:
            # A deployment names the plan it deploys, so the deployment
            # of an environment does not take the last plan of the page.
            plan = app.state.plans.get(payload.plan_id)
            if plan is None:
                raise HTTPException(status_code=404, detail="unknown plan")
        else:
            plan = list(app.state.plans.values())[-1]
        if not payload.approver.strip():
            # The approver names the person who accepted the change, so
            # the job record and the audit log carry a name and not a
            # placeholder.
            raise HTTPException(
                status_code=400,
                detail=(
                    "the approver name is required: it names the person who"
                    " approved the change"
                ),
            )
        if plan.request.target == "vm":
            # The portal deploys the local path and the cloud path. A plan
            # of the machine path is refused with the command that deploys
            # it, instead of failing with an error nobody can act on.
            raise HTTPException(
                status_code=400,
                detail=(
                    "the plan was built for the machine path, and the portal"
                    " deploys the local path and the cloud path. Deploy a plan"
                    " of the machine path with 'deploy-agent vm-deploy --plan"
                    " <the plan file>'."
                ),
            )
        try:
            if plan.request.target == "local":
                # The local path runs against the cluster of the machine that
                # runs the portal, so the portal builds the image, pushes it
                # and applies the manifests itself. The deployment goes on
                # in the background, so the portal watches it while it runs.
                job = agent.start_deploy(plan, payload.approver)
            else:
                # The build runs in Azure DevOps and the portal watches it
                # from here, so the reader sees the run while it works.
                job = agent.start_execute(plan, payload.approver)
        except ConfigurationError as error:
            raise AgentFailure(
                "configuration",
                "The agent is not configured for this",
                error.message,
                hint=error.hint,
                detail=error.message,
            ) from error
        except HTTPException:
            raise
        except Exception as error:
            # A failure the agent did not expect is still a reason, and
            # the operator has to read it to fix it. The reason is
            # redacted, and the trail keeps the attempt.
            LOGGER.exception("the deployment of the plan %s failed", plan.id)
            detail = readable_failure(error, "the deployment")
            agent.audit.record(
                "deployment.failed",
                plan_id=plan.id,
                approver=payload.approver,
                target=plan.request.target,
                reason=detail,
            )
            # The history keeps the attempt, so the reader sees that the
            # deployment failed and why, without running it again.
            agent.record_job(
                DeploymentJob(
                    id=uuid.uuid4().hex[:12],
                    plan_id=plan.id,
                    status="failed",
                    build_status="failed",
                    build_result=detail,
                    approved_by=payload.approver,
                    approved_at=utc_now(),
                    extra={"target": plan.request.target, "mode": plan.request.target},
                )
            )
            raise AgentFailure(
                "unexpected",
                "The deployment failed",
                detail,
                hint="Read the log of the portal: it carries the detail of the failure.",
                detail=redact(str(error), credential_values()),
                status_code=500,
            ) from error
        return job.model_dump()

    @app.get("/api/jobs/{job_id}", dependencies=guard)
    def get_job(job_id: str) -> dict:
        job = agent.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="unknown job")
        return job.model_dump()

    @app.get("/api/deployments", dependencies=guard)
    def list_deployments(
        service: str = "",
        target: str = "",
        status: str = "",
        limit: int = 0,
    ) -> dict:
        """Return the deployments of the agent, the newest first.

        The history is read from the ledger, so it survives a restart of
        the portal. The filters narrow it to one service, one path or one
        state.
        """
        records = agent.ledger.list(
            service=service.strip(),
            target=target.strip(),
            status=status.strip(),
            limit=limit,
        )
        return {"deployments": [record.model_dump() for record in records]}

    @app.get("/api/deployments/{deployment_id}", dependencies=guard)
    def get_deployment(deployment_id: str) -> dict:
        """Return one deployment of the history."""
        record = agent.ledger.get(deployment_id)
        if record is None:
            raise HTTPException(status_code=404, detail="unknown deployment")
        return record.model_dump()

    @app.get("/api/services", dependencies=guard)
    def list_services() -> dict:
        """Return one entry per service, with its deployments and its issues.

        The findings of the deployments of a service are grouped, so a
        finding that repeats is a problem of the service and not of one
        run.
        """
        return {"services": agent.ledger.services()}

    @app.post("/api/plans/{plan_id}/environment", dependencies=guard)
    def create_environment(plan_id: str, payload: EnvironmentPayload) -> dict:
        """Build the plan of the environment of a branch.

        The environment has its own namespace and its own address, so
        the branch is tested without touching the production
        environment. The deployment of the environment is a deployment of
        its own and needs an approval of its own.
        """
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        if agent.change_target(plan) == "local":
            # The branch lives only in the working copy of the machine,
            # so the agent has no branch to build an environment from.
            raise HTTPException(
                status_code=400,
                detail=(
                    "the change of this deployment stays in the working copy,"
                    " so it has no branch to build an environment from"
                ),
            )
        try:
            environment = agent.environment_plan(
                plan, payload.branch, payload.repository_token
            )
        except ConfigurationError as error:
            detail = error.message
            if error.hint:
                detail = f"{detail} {error.hint}"
            raise HTTPException(status_code=400, detail=detail) from error
        agent.register_plan(environment)
        app.state.plans[environment.id] = environment
        return environment.model_dump()

    @app.post("/api/jobs/{job_id}/observe", dependencies=guard)
    def observe_job(job_id: str) -> dict:
        job = agent.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="unknown job")
        # The observation reaches the cluster the job was deployed against,
        # which is not always the cluster kubectl selects by default.
        bound = agent.bound_to(
            context=str(job.extra.get("context", "")),
            kubeconfig=str(job.extra.get("kubeconfig", "")),
        )
        plan = app.state.plans.get(job.plan_id)
        if plan is not None:
            bound.register_plan(plan)
        if job.status == "pipeline_created":
            # The run of the cloud path is still going, so the
            # observation waits for it before it reads the workload.
            bound.wait_for_build(job)
        return bound.observe(job).model_dump()

    @app.post("/api/jobs/{job_id}/suggestion", dependencies=guard)
    def suggest_job_steps(job_id: str) -> dict:
        """Return the steps that would fix the findings of a job.

        The steps of a job carry the identifier of the remediation
        action, so a step the reader chooses is applied under the same
        approval and the same allowlist as any other remediation.
        """
        job = agent.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="unknown job")
        plan = app.state.plans.get(job.plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        suggestions = agent.suggestion(plan, job.findings)
        return {"suggestions": [item.model_dump() for item in suggestions]}

    @app.get("/api/jobs/{job_id}/remediation", dependencies=guard)
    def list_remediation(job_id: str) -> dict:
        job = agent.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="unknown job")
        actions = agent.propose_remediation(job)
        return {"actions": [action.model_dump() for action in actions]}

    @app.post("/api/jobs/{job_id}/remediate", dependencies=guard)
    def remediate_job(job_id: str, payload: RemediationPayload) -> dict:
        job = agent.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="unknown job")
        # The change reaches the cluster the job was deployed against,
        # which is not always the cluster kubectl selects by default.
        bound = agent.bound_to(
            context=str(job.extra.get("context", "")),
            kubeconfig=str(job.extra.get("kubeconfig", "")),
        )
        plan = app.state.plans.get(job.plan_id)
        if plan is not None:
            bound.register_plan(plan)
        try:
            action = bound.resolve_action(job, payload.action_id)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        try:
            return bound.remediate(job, action.id, payload.approver).model_dump()
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error

    return app


app = create_app()
