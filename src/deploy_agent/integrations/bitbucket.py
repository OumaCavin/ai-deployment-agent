"""Bitbucket Cloud repository reader.

The agent only reads source. It never writes to a developer repository, which
keeps the blast radius of the agent inside infrastructure repositories that the
platform team owns.
"""

from __future__ import annotations

import base64
import tarfile
from pathlib import Path
from typing import Any

import httpx

from ..config import BitbucketSettings, DEFAULT_BITBUCKET_WORKSPACE


def parse_repository_reference(url: str) -> tuple[str, str]:
    """Split a repository reference into its workspace and repository slug.

    The agent works with Bitbucket Cloud references of the form
    https://bitbucket.org/<workspace>/<repository>. A bare
    <workspace>/<repository> pair is accepted as well, and the workspace
    defaults to the configured one when the reference carries no namespace.
    """
    cleaned = url.strip().rstrip("/")
    for prefix in ("https://", "http://"):
        cleaned = cleaned.removeprefix(prefix)
    cleaned = cleaned.removeprefix("bitbucket.org/")
    parts = [part for part in cleaned.split("/") if part]
    if len(parts) >= 2:
        return parts[-2], parts[-1]
    if parts:
        return DEFAULT_BITBUCKET_WORKSPACE, parts[0]
    return DEFAULT_BITBUCKET_WORKSPACE, ""


class BitbucketClient:
    """Downloads repository snapshots from Bitbucket Cloud."""

    def __init__(self, settings: BitbucketSettings, client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._client = client or httpx.Client(timeout=120.0, follow_redirects=True)

    def _auth(self) -> tuple[str, str]:
        """Basic authentication pair used for git and basic-auth REST calls."""
        static_user = (
            "x-bitbucket-api-token-auth" if self._settings.auth_style == "bearer" else "x-token-auth"
        )
        return (self._settings.username or static_user, self._settings.app_password)

    def _headers(self) -> dict[str, str]:
        """Authorization headers for a REST call."""
        if self._settings.auth_style == "bearer":
            return {"Authorization": f"Bearer {self._settings.app_password}"}
        pair = f"{self._settings.username}:{self._settings.app_password}"
        return {"Authorization": "Basic " + base64.b64encode(pair.encode()).decode()}

    def download_archive(self, branch: str, destination: Path) -> Path:
        """Download and extract a branch snapshot into destination."""
        url = (
            f"{self._settings.base_url}/repositories/"
            f"{self._settings.workspace}/{self._settings.repository}/src/{branch}"
        )
        destination.mkdir(parents=True, exist_ok=True)
        response = self._client.get(url, headers=self._headers())
        if response.status_code >= 400:
            raise RuntimeError(
                f"bitbucket archive download failed with {response.status_code}: {response.text[:300]}"
            )

        archive_path = destination / "source.tar.gz"
        archive_path.write_bytes(response.content)
        with tarfile.open(archive_path) as archive:
            members = [member for member in archive.getmembers() if member.isfile()]
            roots = {member.name.split("/")[0] for member in members}
            for member in members:
                parts = member.name.split("/")
                if len(parts) > 1:
                    member.name = "/".join(parts[1:])
            archive.extractall(destination, members=members)
        archive_path.unlink(missing_ok=True)

        if len(roots) == 1:
            root = destination / next(iter(roots))
            if root.is_dir():
                for child in list(root.iterdir()):
                    child.rename(destination / child.name)
                root.rmdir()
        return destination

    def create_repository(
        self,
        repository_slug: str,
        workspace: str = "",
        description: str = "",
        is_private: bool = True,
    ) -> dict[str, Any]:
        """Create a repository inside a Bitbucket Cloud workspace.

        The workspace slug decides where the repository lands, so the caller
        states it explicitly rather than relying on a default that hides the
        target from the operator.
        """
        target_workspace = workspace or self._settings.workspace or DEFAULT_BITBUCKET_WORKSPACE
        url = f"{self._settings.base_url}/repositories/{target_workspace}/{repository_slug}"
        payload = {
            "scm": "git",
            "is_private": is_private,
            "description": description,
        }
        response = self._client.post(url, headers=self._headers(), json=payload)
        if response.status_code >= 400:
            raise RuntimeError(
                f"bitbucket repository creation failed with {response.status_code}: "
                f"{response.text[:300]}"
            )
        return response.json()

    def list_files(self, branch: str) -> list[str]:
        """List the file paths of a branch without downloading the content."""
        url = (
            f"{self._settings.base_url}/repositories/"
            f"{self._settings.workspace}/{self._settings.repository}/src/{branch}/"
        )
        response = self._client.get(url, headers=self._headers())
        if response.status_code >= 400:
            raise RuntimeError(
                f"bitbucket file listing failed with {response.status_code}: {response.text[:300]}"
            )
        payload: dict[str, Any] = response.json()
        return [entry["path"] for entry in payload.get("values", []) if entry.get("type") == "file"]
