"""HTTP portal for the deployment agent.

The portal exposes a small, explicit surface: build a plan, publish it,
execute it under an approval, observe the workload, and approve a remediation.
"""

from __future__ import annotations

from pathlib import Path

import hmac

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .appconfig import load_app_configuration
from .config import Settings
from .envfile import find_env_file, load_env_file, sanitize_environment
from .models import DeploymentRequest
from .orchestrator import DeploymentAgent

PORTAL_DIR = Path(__file__).resolve().parent / "portal"


class ApprovalPayload(BaseModel):
    """Approver identity for a state-changing action."""

    approver: str


class RemediationPayload(BaseModel):
    """Selection of one remediation action and its approver."""

    action_id: str
    approver: str


class PublishPayload(BaseModel):
    """Destination for the generated artifacts."""

    destination: str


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

    if PORTAL_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=PORTAL_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(PORTAL_DIR / "index.html")

    @app.get("/api/health")
    def health() -> dict:
        return {
            "status": "ok",
            "dry_run": settings.dry_run,
            "azure_devops_configured": agent.azure_devops_configured,
            "bitbucket_configured": agent.bitbucket_configured,
            "llm_available": agent.llm_available,
        }

    @app.post("/api/plans", dependencies=guard)
    def create_plan(request: DeploymentRequest) -> dict:
        plan = agent.plan(request)
        agent.register_plan(plan)
        app.state.plans[plan.id] = plan
        return plan.model_dump()

    @app.post("/api/plans/{plan_id}/publish", dependencies=guard)
    def publish_plan(plan_id: str, payload: PublishPayload) -> dict:
        plan = app.state.plans.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="unknown plan")
        destination = Path(payload.destination).expanduser().resolve()
        agent.publish(plan, destination)
        return {"plan_id": plan_id, "destination": str(destination)}

    @app.post("/api/jobs", dependencies=guard)
    def create_job(payload: ApprovalPayload) -> dict:
        if not app.state.plans:
            raise HTTPException(status_code=400, detail="no plan available")
        plan = list(app.state.plans.values())[-1]
        job = agent.execute(plan, payload.approver)
        return job.model_dump()

    @app.get("/api/jobs/{job_id}", dependencies=guard)
    def get_job(job_id: str) -> dict:
        job = agent.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="unknown job")
        return job.model_dump()

    @app.post("/api/jobs/{job_id}/observe", dependencies=guard)
    def observe_job(job_id: str) -> dict:
        job = agent.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="unknown job")
        return agent.observe(job).model_dump()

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
        try:
            action = agent.resolve_action(job, payload.action_id)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        try:
            return agent.remediate(job, action.id, payload.approver).model_dump()
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error

    return app


app = create_app()
