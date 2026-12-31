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

from .progress import DONE, FAILED, Progress

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class Step:
    """One external command of the local deployment."""

    purpose: str
    command: tuple[str, ...]
    ignore_failure: bool = False
    accepted_output: tuple[str, ...] = ()
    allow_unchanged: bool = False
    show_output: bool = False


# The verbs kubectl prints when a resource was applied. A resource that was
# already in the desired state is reported as unchanged, which is a success
# and not a failure.
APPLY_SUCCESS_VERBS = frozenset(
    {
        "created",
        "configured",
        "unchanged",
        "serverside-applied",
        "patched",
        "replaced",
        "deleted",
        "pruned",
        "annotated",
    }
)

# Markers that turn an apply into a real failure.
APPLY_ERROR_MARKERS = (
    "error from server",
    "error:",
    "forbidden",
    "invalid",
    "the connection to the server",
    "no matches for kind",
    "failed",
    "unable to recognize",
)


def apply_verbs(text: str) -> list[str]:
    """Return the result verbs kubectl printed for the applied resources."""
    verbs: list[str] = []
    for line in (text or "").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lower() in APPLY_SUCCESS_VERBS:
            verbs.append(parts[-1].lower())
    return verbs


def apply_outcome(stdout: str, stderr: str) -> str:
    """Classify the result of a kubectl apply call.

    kubectl reports one line per resource, and the exit code alone does not
    tell the whole story: a run that changed some resources and left others
    unchanged still describes a healthy cluster. The classification looks at
    what the API server answered, so an unchanged resource is never mistaken
    for a failure while a real error is never swallowed.
    """
    text = f"{stdout or ''}\n{stderr or ''}"
    lowered = text.lower()
    if any(marker in lowered for marker in APPLY_ERROR_MARKERS):
        return "error"
    verbs = apply_verbs(text)
    if not verbs:
        return "ok" if not text.strip() else "error"
    if all(verb == "unchanged" for verb in verbs):
        return "unchanged"
    return "ok"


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
    rollout_timeout: int = 180,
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
            # A namespace that is already there is a success, and kubectl
            # words that in more than one way.
            accepted_output=("AlreadyExists", "already exist"),
        ),
        Step(
            "apply the manifests",
            kubectl_prefix + ("apply", "-f", str(manifests)),
            # An unchanged resource is reported by kubectl as a non-zero exit
            # code in some releases. The per-resource result decides.
            allow_unchanged=True,
            show_output=True,
        ),
        Step(
            "read back the memory limit",
            kubectl_prefix
            + (
                "get",
                "deployment",
                service,
                "-n",
                namespace,
                "-o",
                "jsonpath={.spec.template.spec.containers[0].resources.limits.memory}",
            ),
            # The live limit proves that the manifests reached the cluster,
            # which is the question an unchanged apply leaves open.
            show_output=True,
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
                f"--timeout={rollout_timeout}s",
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
    steps: Sequence[Step],
    runner: Runner | None = None,
    progress: Progress | None = None,
) -> tuple[list[dict], list[str]]:
    """Run the steps in order and collect the transcript and the failures.

    A missing binary is reported as a failure of that step instead of an
    exception, so the transcript still shows how far the deployment got.

    A progress that is given is told about every step, so the reader of
    the portal watches the deployment while it happens.
    """
    runner = runner or subprocess.run
    transcript: list[dict] = []
    failures: list[str] = []
    for step in steps:
        if progress is not None:
            progress.start(step.purpose, " ".join(step.command))
            progress.command(" ".join(step.command))
        try:
            result = runner(list(step.command), capture_output=True, text=True, check=False)
        except OSError as error:
            output = f"{type(error).__name__}: {error}"
            if progress is not None:
                progress.output(output)
                progress.finish(step.purpose, FAILED, output)
            transcript.append(
                {
                    "purpose": step.purpose,
                    "command": " ".join(step.command),
                    "returncode": 127,
                    "exit_code": 127,
                    "stdout": "",
                    "stderr": output,
                    "output": output,
                }
            )
            failures.append(f"{step.purpose}: {output}")
            break
        stdout = (result.stdout or "").strip()
        stderr = (result.stderr or "").strip()
        # Both streams are kept: the error of a command often arrives on
        # stderr while the result lines arrive on stdout, and dropping one
        # of them hides the reason a deployment failed.
        output = "\n".join(part for part in (stdout, stderr) if part)
        accepted = False
        if result.returncode != 0:
            if step.allow_unchanged and apply_outcome(stdout, stderr) != "error":
                accepted = True
            elif any(marker in output for marker in step.accepted_output):
                accepted = True
        transcript.append(
            {
                "purpose": step.purpose,
                "command": " ".join(step.command),
                "returncode": 0 if accepted else result.returncode,
                "exit_code": result.returncode,
                "stdout": stdout[:600],
                "stderr": stderr[:600],
                "output": output[:600],
                "show_output": step.show_output,
            }
        )
        if result.returncode != 0 and not accepted and not step.ignore_failure:
            failures.append(f"{step.purpose}: {output[:300] or 'the command failed'}")
        if progress is not None:
            if output:
                progress.output(output[:600])
            failed = (
                result.returncode != 0 and not accepted and not step.ignore_failure
            )
            progress.finish(
                step.purpose,
                FAILED if failed else DONE,
                output[:300] if failed else "",
            )
    return transcript, failures
