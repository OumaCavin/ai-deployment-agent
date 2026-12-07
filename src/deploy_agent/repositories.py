"""Dynamic repository references.

The platform serves several teams, so the repository a developer submits is
never a fixed one. An address is therefore parsed into the provider, the
owner and the repository, and the provider decides which connector reads
the source. An address of an unsupported host is refused with a clear
message rather than being sent to the wrong connector.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


class RepositoryAccessError(RuntimeError):
    """Raised when a repository cannot be read with the given credential."""

# The providers the platform reads source from.
BITBUCKET = "bitbucket"
GITHUB = "github"

# The host of each provider, used to recognise an address.
_HOSTS = {
    "bitbucket.org": BITBUCKET,
    "github.com": GITHUB,
    "www.github.com": GITHUB,
    "www.bitbucket.org": BITBUCKET,
}


@dataclass(frozen=True)
class RepositoryReference:
    """The parts of a repository address."""

    provider: str
    owner: str
    repository: str
    url: str = ""

    @property
    def slug(self) -> str:
        """Return the owner and the repository as one address."""
        return f"{self.owner}/{self.repository}"

    @property
    def clone_host(self) -> str:
        """Return the host the repository is cloned from."""
        return "bitbucket.org" if self.provider == BITBUCKET else "github.com"


def _clean(url: str) -> str:
    """Strip the decorations of a repository address."""
    cleaned = (url or "").strip()
    for prefix in ("https://", "http://", "ssh://", "git://"):
        cleaned = cleaned.removeprefix(prefix)
    if cleaned.startswith("git@"):
        cleaned = cleaned[4:].replace(":", "/", 1)
    cleaned = cleaned.removesuffix(".git").rstrip("/")
    return cleaned


# The characters a name of a workload may hold in Kubernetes.
_UNSAFE_NAME = re.compile(r"[^a-z0-9-]+")


def service_name_from_url(url: str) -> str:
    """Return a name a workload may carry, taken from the address.

    A developer who pastes the address of a repository should not have to
    invent a second name for the same application, so the name of the
    repository becomes the name of the workload. The name is reduced to
    the characters Kubernetes accepts.
    """
    cleaned = _clean(url)
    candidate = cleaned.rsplit("/", 1)[-1] if "/" in cleaned else cleaned
    candidate = candidate.lower()
    candidate = _UNSAFE_NAME.sub("-", candidate)
    candidate = re.sub(r"-{2,}", "-", candidate).strip("-")
    return candidate[:63].strip("-")


def parse_repository_url(url: str, default_owner: str = "") -> RepositoryReference:
    """Return the parts of a Bitbucket or GitHub address.

    The form ``<owner>/<repository>`` names a repository of the internal
    host. An address of any other host is refused, because sending it to
    the wrong connector would leak a credential to a service that has no
    business seeing it.
    """
    cleaned = _clean(url)
    if not cleaned:
        raise ValueError("the repository address is empty")
    if cleaned.startswith("/") or cleaned.startswith("."):
        raise ValueError(
            f"the address {url!r} is a local path, not the address of a repository"
        )

    parts = [part for part in cleaned.split("/") if part]
    if len(parts) == 1:
        if not default_owner:
            raise ValueError(
                f"the address {url!r} names no owner, so the repository cannot be read"
            )
        return RepositoryReference(
            provider=BITBUCKET, owner=default_owner, repository=parts[0], url=url
        )

    if len(parts) == 2:
        host = parts[0].lower()
        if host in _HOSTS:
            raise ValueError(
                f"the address {url!r} names the host {host!r} but no repository"
            )
        # A pair without a host names a repository of the internal host.
        return RepositoryReference(
            provider=BITBUCKET, owner=parts[0], repository=parts[1], url=url
        )

    host = parts[0].lower()
    provider = _HOSTS.get(host)
    if provider is None:
        raise ValueError(
            f"the host {host!r} is not supported; the platform reads Bitbucket and GitHub"
        )
    owner, repository = parts[1], parts[2]
    if len(parts) > 3:
        # A repository that lives in a folder of a repository, for example
        # the monorepo layout many teams use.
        repository = "/".join(parts[2:])
    return RepositoryReference(
        provider=provider, owner=owner, repository=repository, url=url
    )
