"""Bitbucket Cloud repository reader.

The agent only reads source. It never writes to a developer repository, which
keeps the blast radius of the agent inside infrastructure repositories that the
platform team owns.
"""

from __future__ import annotations

import tarfile
from pathlib import Path
from typing import Any

import httpx

from ..config import BitbucketSettings


class BitbucketClient:
    """Downloads repository snapshots from Bitbucket Cloud."""

    def __init__(self, settings: BitbucketSettings, client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._client = client or httpx.Client(timeout=120.0, follow_redirects=True)

    def _auth(self) -> tuple[str, str]:
        return (self._settings.username or "x-token-auth", self._settings.app_password)

    def download_archive(self, branch: str, destination: Path) -> Path:
        """Download and extract a branch snapshot into destination."""
        url = (
            f"{self._settings.base_url}/repositories/"
            f"{self._settings.workspace}/{self._settings.repository}/src/{branch}"
        )
        destination.mkdir(parents=True, exist_ok=True)
        response = self._client.get(url, auth=self._auth())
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

    def list_files(self, branch: str) -> list[str]:
        """List the file paths of a branch without downloading the content."""
        url = (
            f"{self._settings.base_url}/repositories/"
            f"{self._settings.workspace}/{self._settings.repository}/src/{branch}/"
        )
        response = self._client.get(url, auth=self._auth())
        if response.status_code >= 400:
            raise RuntimeError(
                f"bitbucket file listing failed with {response.status_code}: {response.text[:300]}"
            )
        payload: dict[str, Any] = response.json()
        return [entry["path"] for entry in payload.get("values", []) if entry.get("type") == "file"]
