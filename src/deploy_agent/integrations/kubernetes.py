"""Kubernetes access through the kubectl command line.

kubectl is the interface Azure Pipelines itself uses in the Kubernetes
manifest and kubectl tasks, so the agent and the pipeline agree on what the
cluster sees.
"""

from __future__ import annotations

import json
import subprocess
from typing import Callable, Sequence

from ..config import KubernetesSettings

Runner = Callable[..., subprocess.CompletedProcess]


class KubernetesError(RuntimeError):
    """Raised when a kubectl call fails."""


class KubernetesClient:
    """Small kubectl wrapper covering the operations the agent needs."""

    def __init__(self, settings: KubernetesSettings, runner: Runner | None = None) -> None:
        self._settings = settings
        self._runner = runner or subprocess.run

    def _kubectl(self, args: Sequence[str], namespace: str | None = None) -> subprocess.CompletedProcess:
        command = ["kubectl"]
        if self._settings.context:
            command += ["--context", self._settings.context]
        if namespace:
            command += ["--namespace", namespace]
        command += list(args)
        return self._runner(command, capture_output=True, text=True, check=False)

    def apply(self, manifest_paths: Sequence[str], namespace: str) -> str:
        """Apply manifests to the cluster."""
        result = self._kubectl(["apply", "-f", *manifest_paths], namespace=namespace)
        if result.returncode != 0:
            raise KubernetesError(f"kubectl apply failed: {result.stderr.strip()[:400]}")
        return result.stdout.strip()

    def _plain(self, args: Sequence[str]) -> subprocess.CompletedProcess:
        """Run a kubectl command that takes no namespace and no context."""
        command = ["kubectl"]
        if self._settings.kubeconfig:
            command += ["--kubeconfig", self._settings.kubeconfig]
        command += list(args)
        try:
            return self._runner(command, capture_output=True, text=True, check=False)
        except OSError as error:
            return subprocess.CompletedProcess(
                command, 127, "", f"{type(error).__name__}: {error}"
            )

    def contexts(self) -> list[str]:
        """List the contexts the kubeconfig holds."""
        result = self._plain(["config", "get-contexts", "-o", "name"])
        if result.returncode != 0:
            return []
        return [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]

    def current_context(self) -> str:
        """Return the context kubectl uses by default."""
        result = self._plain(["config", "current-context"])
        if result.returncode != 0:
            return ""
        return (result.stdout or "").strip()

    def probe(
        self, args: Sequence[str], context: str = "", namespace: str | None = None
    ) -> tuple[int, str]:
        """Run a kubectl command and report its status without raising.

        The caller decides what a failure means, which is what a preflight
        check needs.
        """
        command = ["kubectl"]
        if context:
            command += ["--context", context]
        if namespace:
            command += ["--namespace", namespace]
        command += list(args)
        try:
            result = self._runner(command, capture_output=True, text=True, check=False)
        except OSError as error:
            return 127, f"{type(error).__name__}: {error}"
        return result.returncode, (result.stderr or result.stdout or "").strip()

    def get_pods(self, namespace: str, selector: str | None = None) -> list[dict]:
        """Return the pod objects in a namespace as dictionaries."""
        args = ["get", "pods", "-o", "json"]
        if selector:
            args += ["-l", selector]
        result = self._kubectl(args, namespace=namespace)
        if result.returncode != 0:
            raise KubernetesError(f"kubectl get pods failed: {result.stderr.strip()[:400]}")
        try:
            payload = json.loads(result.stdout or "{}")
        except json.JSONDecodeError:
            return []
        return payload.get("items", [])

    def pod_states(self, namespace: str, selector: str | None = None) -> list[dict]:
        """Return a compact status summary per pod."""
        states: list[dict] = []
        for pod in self.get_pods(namespace, selector):
            status = pod.get("status", {})
            container_states = status.get("containerStatuses") or []
            last_state = {}
            for container in container_states:
                last = (container.get("lastState") or {}).get("terminated") or {}
                if last:
                    last_state = last
            states.append(
                {
                    "name": pod.get("metadata", {}).get("name", ""),
                    "phase": status.get("phase", ""),
                    "reason": status.get("reason", ""),
                    "message": status.get("message", ""),
                    "restarts": sum(
                        int(container.get("restartCount", 0)) for container in container_states
                    ),
                    "last_exit_code": last_state.get("exitCode"),
                    "last_reason": last_state.get("reason", ""),
                }
            )
        return states

    def logs(self, namespace: str, pod: str, previous: bool = False, tail: int = 200) -> str:
        """Read container logs, optionally from the previous crashed instance."""
        args = ["logs", pod, f"--tail={tail}"]
        if previous:
            args.append("--previous")
        result = self._kubectl(args, namespace=namespace)
        if result.returncode != 0:
            return result.stderr.strip()
        return result.stdout.strip()

    def describe(self, namespace: str, pod: str) -> str:
        """Describe a pod, which carries the event trail."""
        result = self._kubectl(["describe", "pod", pod], namespace=namespace)
        return (result.stdout or result.stderr).strip()

    def events(self, namespace: str, selector: str | None = None) -> list[str]:
        """Return recent warning events for a workload."""
        args = ["get", "events", "-o", "json"]
        if selector:
            args += ["-l", selector]
        result = self._kubectl(args, namespace=namespace)
        if result.returncode != 0:
            return []
        try:
            payload = json.loads(result.stdout or "{}")
        except json.JSONDecodeError:
            return []
        messages: list[str] = []
        for item in payload.get("items", []):
            reason = item.get("reason", "")
            message = item.get("message", "")
            count = item.get("count", 1)
            messages.append(f"{reason} ({count}): {message}")
        return messages

    def rollout_status(self, namespace: str, deployment: str) -> str:
        """Wait for a deployment rollout to settle."""
        result = self._kubectl(
            ["rollout", "status", f"deployment/{deployment}", "--timeout=180s"],
            namespace=namespace,
        )
        return (result.stdout or result.stderr).strip()

    def run_admin(self, args: Sequence[str], namespace: str | None = None) -> str:
        """Run an allowlisted administrative kubectl command."""
        result = self._kubectl(args, namespace=namespace)
        if result.returncode != 0:
            raise KubernetesError(f"kubectl {' '.join(args)} failed: {result.stderr.strip()[:400]}")
        return result.stdout.strip()

    def ingress_host(self, namespace: str, ingress: str) -> str:
        """Read the host name of an ingress object."""
        args = ["get", "ingress", ingress, "-o", "json"]
        result = self._kubectl(args, namespace=namespace)
        if result.returncode != 0:
            return ""
        try:
            payload = json.loads(result.stdout or "{}")
        except json.JSONDecodeError:
            return ""
        rules = payload.get("spec", {}).get("rules", [])
        for rule in rules:
            if rule.get("host"):
                return rule["host"]
        return ""
