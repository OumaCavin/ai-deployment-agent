"""GitHub repository reader.

The platform reads source from GitHub as well as from Bitbucket, so a team
that keeps its application on GitHub can deploy it with the same portal and
the same artifacts. The agent only reads: it never writes to a developer
repository.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Callable

import httpx

from ..repositories import RepositoryAccessError
from . import git

API_ROOT = "https://api.github.com"
CLONE_HOST = "github.com"

Runner = Callable[..., subprocess.CompletedProcess]


class GitHubClient:
    """Reads repositories of GitHub."""

    def __init__(
        self,
        token: str = "",
        client: httpx.Client | None = None,
        runner: Runner | None = None,
    ) -> None:
        self._token = token or os.environ.get("GITHUB_TOKEN", "") or os.environ.get(
            "GH_TOKEN", ""
        )
        self._client = client or httpx.Client(timeout=60.0, follow_redirects=True)
        self._runner = runner or subprocess.run

    @property
    def authenticated(self) -> bool:
        """Whether a credential is available."""
        return bool(self._token)

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def repository(self, owner: str, repository: str) -> dict[str, Any]:
        """Return the metadata of a repository.

        The call is the pre-flight check of the access: it answers before
        any artifact is generated, so a wrong credential or a repository
        that does not exist is reported while it can still be corrected.
        """
        url = f"{API_ROOT}/repos/{owner}/{repository}"
        response = self._client.get(url, headers=self._headers())
        if response.status_code >= 400:
            reason = self._reason(response.status_code)
            raise RepositoryAccessError(
                f"the repository {owner}/{repository} cannot be read: {reason}"
            )
        return response.json()

    def default_branch(self, owner: str, repository: str) -> str:
        """Return the branch the repository publishes by default."""
        payload = self.repository(owner, repository)
        return str(payload.get("default_branch") or "main")

    def clone_repository(
        self,
        branch: str,
        destination: Path,
        owner: str,
        repository: str,
    ) -> Path:
        """Clone one branch of a repository into destination.

        The credential travels through the environment, so it appears neither
        in the arguments of the process nor in the message git prints.
        """
        url = git.clone_url(CLONE_HOST, owner, repository)
        result = git.clone(
            url,
            branch,
            destination,
            username="x-access-token",
            token=self._token,
            runner=self._runner,
        )
        if result.returncode != 0:
            message = git.redact(
                f"github clone failed: {(result.stderr or '').strip()[:300]}", self._token
            )
            if not self._token:
                message += (
                    " (no credential was used; a private repository needs a token"
                    " with the read scope)"
                )
            raise RepositoryAccessError(message)
        return destination

    def _reason(self, status_code: int) -> str:
        """Explain a refused request in the words of the operator."""
        if status_code == 401:
            return "the token was refused (HTTP 401)"
        if status_code == 403:
            return "the token may lack the permission or the rate limit is reached (HTTP 403)"
        if status_code == 404:
            return (
                "the repository does not exist, or the credential cannot read it"
                " (HTTP 404)"
            )
        return f"HTTP {status_code}"