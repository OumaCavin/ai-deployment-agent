"""Local cluster deployment path.

The proof of concept can be validated without a cloud account. The agent
clones the application source, builds the image with Docker, loads it into a
kind cluster, applies the generated manifests and waits for the rollout. The
artifacts are the same ones the Azure DevOps pipeline would consume, so the
local run exercises the real output of the generators.

Every external command is described before it runs, and the whole list can be
printed without executing anything.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class Step:
    """One external command of the local deployment."""

    purpose: str
    command: tuple[str, ...]
    ignore_failure: bool = False
    accepted_output: tuple[str, ...] = ()


@dataclass
class LocalDeployment:
    """The outcome of a local deployment."""

    image: str = ""
    namespace: str = ""
    service: str = ""
    cluster: str = ""
    steps: list[dict] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    rollout: str = ""
    port_forward: str = ""

    @property
    def succeeded(self) -> bool:
        """Whether every command of the local deployment succeeded."""
        return not self.failures


def local_steps(
    *,
    image: str,
    source_root: Path,
    dockerfile: Path,
    manifests: Path,
    namespace: str,
    service: str,
    cluster: str,
    context: str = "",
    registry: str = "",
    docker: str = "docker",
    kind: str = "kind",
    kubectl: str = "kubectl",
) -> list[Step]:
    """Build the command list of a local deployment.

    The image is built from the generated container file and then either
    pushed to the registry or loaded into the cluster, so the node never has
    to pull it. The manifests are applied with the namespace they name.
    """
    kubectl_prefix = (kubectl,) + (("--context", context) if context else ())
    if registry:
        publish = Step("push the image to the registry", (docker, "push", image))
    else:
        publish = Step(
            "load the image into the cluster",
            (kind, "load", "docker-image", image, "--name", cluster),
        )
    return [
        Step(
            "build the image",
            (docker, "build", "-t", image, "-f", str(dockerfile), str(source_root)),
        ),
        publish,
        Step(
            "create the namespace",
            kubectl_prefix + ("create", "namespace", namespace),
            ignore_failure=True,
            accepted_output=("AlreadyExists",),
        ),
        Step(
            "apply the manifests",
            kubectl_prefix + ("apply", "-f", str(manifests)),
        ),
        Step(
            "wait for the rollout",
            kubectl_prefix
            + (
                "rollout",
                "status",
                f"deployment/{service}",
                "-n",
                namespace,
                "--timeout=180s",
            ),
        ),
    ]


def port_forward_command(
    *,
    service: str,
    namespace: str,
    port: int = 8080,
    context: str = "",
    kubectl: str = "kubectl",
) -> str:
    """Return the command that exposes the service on the local machine."""
    prefix = (kubectl,) + (("--context", context) if context else ())
    return " ".join(
        prefix + ("port-forward", f"service/{service}", "-n", namespace, f"{port}:80")
    )


def run_steps(
    steps: Sequence[Step], runner: Runner | None = None
) -> tuple[list[dict], list[str]]:
    """Run the steps in order and collect the transcript and the failures.

    A missing binary is reported as a failure of that step instead of an
    exception, so the transcript still shows how far the deployment got.
    """
    runner = runner or subprocess.run
    transcript: list[dict] = []
    failures: list[str] = []
    for step in steps:
        try:
            result = runner(list(step.command), capture_output=True, text=True, check=False)
        except OSError as error:
            output = f"{type(error).__name__}: {error}"
            transcript.append(
                {
                    "purpose": step.purpose,
                    "command": " ".join(step.command),
                    "returncode": 127,
                    "output": output,
                }
            )
            failures.append(f"{step.purpose}: {output}")
            break
        output = (result.stdout or result.stderr or "").strip()
        accepted = result.returncode != 0 and any(
            marker in output for marker in step.accepted_output
        )
        transcript.append(
            {
                "purpose": step.purpose,
                "command": " ".join(step.command),
                "returncode": 0 if accepted else result.returncode,
                "output": output[:600],
            }
        )
        if result.returncode != 0 and not accepted and not step.ignore_failure:
            failures.append(f"{step.purpose}: {output[:300] or 'the command failed'}")
    return transcript, failures
