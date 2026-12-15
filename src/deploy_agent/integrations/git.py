"""Git access with a credential that never reaches the command line.

A clone of a private repository needs a credential, and a credential in the
arguments of a process is readable by every other process of the machine.
The credential therefore travels through the environment and an askpass
helper, which is the mechanism git offers for it.
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Sequence

Runner = Callable[..., subprocess.CompletedProcess]

ASKPASS = """#!/bin/sh
case "$1" in
  *sername*) printf '%s' "$DEPLOY_AGENT_GIT_USERNAME" ;;
  *) printf '%s' "$DEPLOY_AGENT_GIT_TOKEN" ;;
esac
"""


def _askpass_helper(directory: Path) -> Path:
    """Write the askpass helper and make it executable."""
    handle, name = tempfile.mkstemp(prefix="deploy-agent-askpass-", suffix=".sh", dir=str(directory))
    helper = Path(name)
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        stream.write(ASKPASS)
    helper.chmod(helper.stat().st_mode | stat.S_IXUSR | stat.S_IRUSR)
    return helper


def clone(
    url: str,
    branch: str,
    destination: Path,
    username: str = "",
    token: str = "",
    runner: Runner | None = None,
    workdir: Path | None = None,
) -> subprocess.CompletedProcess:
    """Clone one branch of a repository into destination.

    The credential is passed through the environment when there is one. The
    address that reaches git carries no secret, so the arguments of the
    process and the message git prints hold none either.
    """
    runner = runner or subprocess.run
    command: list[str] = ["git", "clone", "--quiet", "--depth", "1"]
    if branch:
        command += ["--branch", branch]
    command += [url, str(destination)]

    environment = dict(os.environ)
    helper: Path | None = None
    if token:
        helper = _askpass_helper(workdir or Path(tempfile.gettempdir()))
        environment["GIT_ASKPASS"] = str(helper)
        environment["GIT_TERMINAL_PROMPT"] = "0"
        environment["DEPLOY_AGENT_GIT_USERNAME"] = username
        environment["DEPLOY_AGENT_GIT_TOKEN"] = token
    try:
        return runner(command, capture_output=True, text=True, check=False, env=environment)
    finally:
        if helper is not None:
            try:
                helper.unlink()
            except OSError:
                pass


def run(
    destination: Path,
    arguments: Sequence[str],
    runner: Runner | None = None,
) -> subprocess.CompletedProcess:
    """Run a git command in a checkout.

    The command carries no credential, so it needs nothing but the
    checkout itself.
    """
    runner = runner or subprocess.run
    return runner(
        ["git", *arguments],
        cwd=str(destination),
        capture_output=True,
        text=True,
        check=False,
    )


def push(
    destination: Path,
    branch: str,
    remote: str = "origin",
    username: str = "",
    token: str = "",
    runner: Runner | None = None,
) -> subprocess.CompletedProcess:
    """Push a branch of a checkout to its remote.

    The credential travels through the environment, as it does for the
    clone, so the address that reaches git carries no secret.
    """
    runner = runner or subprocess.run
    command: list[str] = ["git", "push", "--quiet", remote, branch]

    environment = dict(os.environ)
    helper: Path | None = None
    if token:
        helper = _askpass_helper(destination)
        environment["GIT_ASKPASS"] = str(helper)
        environment["GIT_TERMINAL_PROMPT"] = "0"
        environment["DEPLOY_AGENT_GIT_USERNAME"] = username
        environment["DEPLOY_AGENT_GIT_TOKEN"] = token
    try:
        return runner(
            command,
            cwd=str(destination),
            capture_output=True,
            text=True,
            check=False,
            env=environment,
        )
    finally:
        if helper is not None:
            try:
                helper.unlink()
            except OSError:
                pass


def branch_of(destination: Path, runner: Runner | None = None) -> str:
    """Return the branch a checkout sits on.

    A clone that names no branch follows the default branch of the
    remote, so the branch it landed on is read from the checkout itself.
    """
    runner = runner or subprocess.run
    result = runner(
        ["git", "-C", str(destination), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return ""
    branch = (result.stdout or "").strip()
    if branch in {"", "HEAD"}:
        return ""
    return branch


def head_commit(destination: Path, runner: Runner | None = None) -> dict[str, str]:
    """Return the commit a checkout holds.

    A branch name alone does not say which code went out, so the short
    hash and the subject of the commit are read from the checkout. A folder
    that is not a checkout holds no commit, and the answer is empty then.
    """
    runner = runner or subprocess.run
    result = runner(
        ["git", "-C", str(destination), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    sha = (result.stdout or "").strip()
    if not sha:
        return {"sha": "", "subject": ""}
    subject = runner(
        ["git", "-C", str(destination), "log", "-1", "--pretty=%s"],
        capture_output=True,
        text=True,
        check=False,
    )
    return {"sha": sha, "subject": (subject.stdout or "").strip()}


def remote_url(destination: Path, name: str = "origin", runner: Runner | None = None) -> str:
    """Return the address of a remote of a checkout.

    An address that is empty means the checkout carries no such remote,
    so nothing can be pushed to it.
    """
    runner = runner or subprocess.run
    result = runner(
        ["git", "-C", str(destination), "remote", "get-url", name],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return ""
    return (result.stdout or "").strip()


def redact(text: str, token: str) -> str:
    """Remove a credential from a message before it is surfaced."""
    if not token:
        return text
    return text.replace(token, "***redacted***")


def clone_url(host: str, owner: str, repository: str) -> str:
    """Return the clone address of a repository, without any credential."""
    return f"https://{host}/{owner}/{repository}.git"


def describe(command: Sequence[str]) -> str:
    """Return a command as a readable string, for a transcript."""
    return " ".join(command)