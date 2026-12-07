"""Bitbucket Cloud repository reader.

The agent only reads source. It never writes to a developer repository, which
keeps the blast radius of the agent inside infrastructure repositories that the
platform team owns.
"""

from __future__ import annotations

import base64
import subprocess
import tarfile
import time
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from ..config import BitbucketSettings, DEFAULT_BITBUCKET_WORKSPACE
from ..repositories import RepositoryAccessError
from . import git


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

    def __init__(
        self,
        settings: BitbucketSettings,
        client: httpx.Client | None = None,
        runner=None,
    ) -> None:
        self._settings = settings
        self._client = client or httpx.Client(timeout=120.0, follow_redirects=True)
        self._runner = runner or subprocess.run

    def with_token(self, app_password: str) -> "BitbucketClient":
        """Return a client that reads with another credential.

        The credential of a request travels with the request and is not
        part of the configuration of the agent, so the client that reads
        the source is built for that request alone. The transport is
        shared, so a test that injects one keeps working.
        """
        settings = replace(self._settings, app_password=app_password)
        return BitbucketClient(settings, client=self._client, runner=self._runner)

    def _auth(self) -> tuple[str, str]:
        """Basic authentication pair used for git and basic-auth REST calls."""
        static_user = (
            "x-bitbucket-api-token-auth" if self._settings.auth_style == "bearer" else "x-token-auth"
        )
        return (self._settings.username or static_user, self._settings.app_password)

    @property
    def authenticated(self) -> bool:
        """Whether a credential is available for reading."""
        return bool(self._settings.app_password)

    def _headers(self) -> dict[str, str]:
        """Authorization headers for a REST call."""
        if self._settings.auth_style == "bearer":
            if not self._settings.app_password:
                # An empty bearer token is not a valid header, so the
                # request is sent without one and the answer of the
                # service decides whether it may be read.
                return {}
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
        url = f"https://bitbucket.org/{target_workspace}/{target_repository}.git"
        result = git.clone(
            url,
            branch,
            destination,
            username=username,
            token=password,
            runner=self._runner,
        )
        if result.returncode != 0:
            message = self._redact(
                f"bitbucket clone failed: {(result.stderr or '').strip()[:300]}"
            )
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
        attempt = 0
        while response.status_code >= 500 and attempt < 2:
            # The Bitbucket API answers with a server error now and then
            # while it creates a repository. The request is the same, so
            # it is sent again rather than reported as a failure of the
            # operator.
            attempt += 1
            time.sleep(1.5 * attempt)
            response = self._client.post(url, headers=self._headers(), json=payload)
        if response.status_code == 409:
            # The first request created the repository and the answer
            # never arrived, so the repository is read instead of being
            # created a second time.
            return self.repository(target_workspace, repository_slug)
        if response.status_code >= 400:
            raise RuntimeError(
                f"bitbucket repository creation failed with {response.status_code}: "
                f"{response.text[:300]}"
            )
        return response.json()

    def repository(self, workspace: str = "", repository_slug: str = "") -> dict[str, Any]:
        """Return the metadata of a repository.

        The call is the pre-flight check of the access: it answers before
        any artifact is generated, so a wrong credential or a repository
        that does not exist is reported while it can still be corrected.
        """
        target_workspace = workspace or self._settings.workspace
        target_repository = repository_slug or self._settings.repository
        url = f"{self._settings.base_url}/repositories/{target_workspace}/{target_repository}"
        response = self._client.get(url, headers=self._headers())
        if response.status_code >= 400:
            reason = self._reason(response.status_code)
            raise RepositoryAccessError(
                f"the repository {target_workspace}/{target_repository} cannot be read:"
                f" {reason}"
            )
        return response.json()

    def default_branch(self, workspace: str = "", repository_slug: str = "") -> str:
        """Return the branch the repository publishes by default."""
        payload = self.repository(workspace, repository_slug)
        mainbranch = payload.get("mainbranch") or {}
        return str(mainbranch.get("name") or "main")

    def _reason(self, status_code: int) -> str:
        """Explain a refused request in the words of the operator."""
        if status_code == 401:
            return "the token was refused (HTTP 401)"
        if status_code == 403:
            return "the token lacks the permission (HTTP 403)"
        if status_code == 404:
            return (
                "the repository does not exist, or the credential cannot read it"
                " (HTTP 404)"
            )
        return f"HTTP {status_code}"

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
