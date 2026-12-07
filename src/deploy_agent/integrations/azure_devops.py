"""Azure DevOps REST client.

Only the endpoints the agent needs are wrapped: pipeline creation, pipeline
runs, build polling and service connection management. Authentication uses a
personal access token sent in the Authorization header; the token never
appears in generated artifacts or in the audit log.
"""

from __future__ import annotations

import base64
from typing import Any

import httpx

from ..config import AzureDevOpsSettings
from ..errors import ConfigurationError


class AzureDevOpsError(RuntimeError):
    """Raised when Azure DevOps rejects a request."""


class AzureDevOpsClient:
    """Thin client over the Azure DevOps REST API."""

    def __init__(self, settings: AzureDevOpsSettings, client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._client = client or httpx.Client(timeout=60.0)

    @property
    def organization_url(self) -> str:
        return f"{self._settings.base_url}/{self._settings.organization}"

    @property
    def project_url(self) -> str:
        if not self._settings.project:
            raise ConfigurationError(
                "no Azure DevOps project is configured",
                hint=(
                    "Set AZURE_DEVOPS_PROJECT in the environment or in a .env file,"
                    " or create one with 'deploy-agent project-create'."
                ),
            )
        return f"{self.organization_url}/{self._settings.project}"

    def _headers(self) -> dict[str, str]:
        token = base64.b64encode(f":{self._settings.pat}".encode()).decode()
        return {
            "Authorization": f"Basic {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, url, headers=self._headers(), **kwargs)
        except httpx.HTTPError as error:
            raise AzureDevOpsError(
                f"{method} {url} failed: {type(error).__name__}. Check the organization"
                " name, the base URL and the network connection."
            ) from error
        if response.status_code >= 400:
            raise AzureDevOpsError(
                f"{method} {url} failed with {response.status_code}: {response.text[:400]}"
            )
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as error:
            raise AzureDevOpsError(
                f"{method} {url} returned a response that is not JSON. Check the"
                " organization name and the base URL."
            ) from error

    def create_pipeline(
        self,
        *,
        name: str,
        folder: str,
        yaml_path: str,
        repository: dict[str, Any],
    ) -> dict[str, Any]:
        """Create a YAML pipeline.

        The Azure DevOps API expects the YAML definition to live in a
        repository the organization can read, so the definition path and the
        repository coordinates travel with the request.
        """
        payload = {
            "name": name,
            "folder": folder,
            "configuration": {
                "type": "yaml",
                "path": yaml_path,
                "repository": repository,
            },
        }
        url = f"{self.project_url}/_apis/pipelines?api-version={self._settings.api_version}"
        return self._request("POST", url, json=payload)

    def run_pipeline(
        self,
        *,
        pipeline_id: int,
        source_repository: dict[str, Any] | None = None,
        variables: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Queue a run of an existing pipeline."""
        payload: dict[str, Any] = {}
        if source_repository:
            payload["resources"] = {
                "repositories": {
                    "source": {
                        "repository": source_repository,
                    }
                }
            }
        if variables:
            payload["variables"] = {key: {"value": value} for key, value in variables.items()}
        url = (
            f"{self.project_url}/_apis/pipelines/{pipeline_id}/runs"
            f"?api-version={self._settings.api_version}"
        )
        return self._request("POST", url, json=payload)

    def get_run(self, pipeline_id: int, run_id: int) -> dict[str, Any]:
        """Read the state and the result of a queued run."""
        url = (
            f"{self.project_url}/_apis/pipelines/{pipeline_id}/runs/{run_id}"
            f"?api-version={self._settings.api_version}"
        )
        return self._request("GET", url)

    def get_build(self, build_id: int) -> dict[str, Any]:
        """Read the status and result of a build."""
        url = f"{self.project_url}/_apis/build/{build_id}?api-version={self._settings.api_version}"
        return self._request("GET", url)

    def list_projects(self) -> list[dict[str, Any]]:
        """List the projects of the organization."""
        url = f"{self.organization_url}/_apis/projects?api-version={self._settings.api_version}"
        payload = self._request("GET", url)
        return payload.get("value", []) if isinstance(payload, dict) else []

    def create_project(
        self,
        *,
        name: str,
        description: str = "",
        visibility: str = "private",
    ) -> dict[str, Any]:
        """Create a project in the organization.

        The project holds the pipeline and the service connections, so it is
        created before anything that lives inside it.
        """
        payload = {
            "name": name,
            "description": description,
            "visibility": visibility,
            "capabilities": {"versionControl": {"sourceControlType": "Git"}},
        }
        url = f"{self.organization_url}/_apis/projects?api-version={self._settings.api_version}"
        return self._request("POST", url, json=payload)

    def list_service_connections(self) -> list[dict[str, Any]]:
        """List the service connections of the target project."""
        url = (
            f"{self.project_url}/_apis/serviceendpoint/endpoints"
            f"?api-version={self._settings.api_version}"
        )
        payload = self._request("GET", url)
        return payload.get("value", []) if isinstance(payload, dict) else []

    def list_service_endpoint_types(self, type_name: str | None = None) -> list[dict[str, Any]]:
        """List the service endpoint types available in the organization."""
        url = (
            f"{self._settings.base_url}/{self._settings.organization}"
            f"/_apis/serviceendpoint/types?api-version={self._settings.api_version}"
        )
        if type_name:
            url += f"&type={type_name}"
        payload = self._request("GET", url)
        return payload.get("value", []) if isinstance(payload, dict) else []

    def create_service_endpoint(self, endpoint: dict[str, Any]) -> dict[str, Any]:
        """Create a service connection in the target project."""
        url = (
            f"{self.project_url}/_apis/serviceendpoint/endpoints"
            f"?api-version={self._settings.api_version}"
        )
        return self._request("POST", url, json=endpoint)
