"""Virtual machine access over SSH.

The agent reaches the machine with the SSH client of the system, the same
way it reaches git, Docker and kubectl. The credential is the private key
of the operator: only the path of the key is configured, so no secret
ever reaches a command line or a log.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable, Sequence

from ..config import VMSettings
from ..errors import ConfigurationError

Runner = Callable[..., subprocess.CompletedProcess]


class VMClient:
    """Runs commands on a virtual machine and copies files to it."""

    def __init__(self, settings: VMSettings, runner: Runner | None = None) -> None:
        self._settings = settings
        self._runner = runner or subprocess.run

    @property
    def configured(self) -> bool:
        """Whether the machine can be reached."""
        return bool(self._settings.host)

    @property
    def directory(self) -> str:
        """Return the directory of the deployment on the machine."""
        return self._settings.directory

    @property
    def compose_command(self) -> str:
        """Return the command that runs the compose file."""
        if self._settings.runtime == "docker":
            return "docker compose"
        return f"{self._settings.runtime} compose"

    @property
    def target(self) -> str:
        """Return the address of the machine as ssh names it."""
        host = self._settings.host
        if self._settings.user:
            return f"{self._settings.user}@{host}"
        return host

    def ssh_command(self, command: Sequence[str]) -> list[str]:
        """Return the command that runs a command on the machine."""
        arguments = ["ssh", "-p", str(self._settings.port)]
        if self._settings.identity_file:
            arguments += ["-i", self._settings.identity_file]
        # A host key that is new is accepted once, and a key that changed is
        # refused, so the agent cannot be redirected to another machine.
        arguments += ["-o", "StrictHostKeyChecking=accept-new", self.target]
        return arguments + list(command)

    def scp_command(self, source: Path, destination: str) -> list[str]:
        """Return the command that copies a file to the machine."""
        arguments = ["scp", "-P", str(self._settings.port)]
        if self._settings.identity_file:
            arguments += ["-i", self._settings.identity_file]
        arguments += ["-o", "StrictHostKeyChecking=accept-new"]
        arguments += [str(source), f"{self.target}:{destination}"]
        return arguments

    def run(self, command: Sequence[str], timeout: int = 300) -> subprocess.CompletedProcess:
        """Run one command on the machine."""
        return self._runner(
            self.ssh_command(command),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )

    def copy(self, source: Path, destination: str, timeout: int = 300) -> subprocess.CompletedProcess:
        """Copy one file to the machine."""
        return self._runner(
            self.scp_command(source, destination),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )

    def require(self) -> None:
        """Refuse to continue when the machine is not configured."""
        if not self._settings.host:
            raise ConfigurationError(
                "the virtual machine is not configured",
                hint=(
                    "Set DEPLOY_AGENT_VM_HOST, and DEPLOY_AGENT_VM_USER when the"
                    " account differs from the one of the shell, in the"
                    " environment file next to the command."
                ),
            )
