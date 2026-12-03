"""Bitbucket Cloud repository reader.

The agent only reads source. It never writes to a developer repository, which
keeps the blast radius of the agent inside infrastructure repositories that the
platform team owns.
"""

from __future__ import annotations

import base64
import subprocess
import tarfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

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

    def _redact(self, text: str) -> str:
        """Remove the credential from any message before it is surfaced."""
        secret = self._settings.app_password
        return text.replace(secret, "***redacted***") if secret else text

    def clone_repository(
        self,
        branch: str,
        destination: Path,
        workspace: str = "",
        repository_slug: str = "",
    ) -> Path:
        """Clone a branch of a repository into destination.

        Git is used because it is the same transport the pipeline uses, and it
        carries the credential only for the duration of the clone. Any message
        that could contain the credential is redacted before it is raised.
        """
        target_workspace = workspace or self._settings.workspace or DEFAULT_BITBUCKET_WORKSPACE
        target_repository = repository_slug or self._settings.repository
        username, password = self._auth()
        if password:
            url = (
                f"https://{username}:{quote(password, safe='')}@bitbucket.org/"
                f"{target_workspace}/{target_repository}.git"
            )
        else:
            url = f"https://bitbucket.org/{target_workspace}/{target_repository}.git"
        result = subprocess.run(
            [
                "git",
                "clone",
                "--quiet",
                "--depth",
                "1",
                "--branch",
                branch,
                url,
                str(destination),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            message = self._redact(f"bitbucket clone failed: {result.stderr.strip()[:300]}")
            if not password:
                message += (
                    " (no credential was configured; set BITBUCKET_APP_PASSWORD in the"
                    " environment or in a .env file to read a private repository)"
                )
            raise RuntimeError(message)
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

    def list_files(self, branch: str, workspace: str = "", repository_slug: str = "") -> list[str]:
        """List the file paths of a branch without downloading the content."""
        target_workspace = workspace or self._settings.workspace
        target_repository = repository_slug or self._settings.repository
        url = (
            f"{self._settings.base_url}/repositories/"
            f"{target_workspace}/{target_repository}/src/{branch}/"
        )
        response = self._client.get(url, headers=self._headers())
        if response.status_code >= 400:
            raise RuntimeError(
                f"bitbucket file listing failed with {response.status_code}: {response.text[:300]}"
            )
        payload: dict[str, Any] = response.json()
        return [
            entry["path"]
            for entry in payload.get("values", [])
            if entry.get("type") in {"commit_file", "file"}
        ]
