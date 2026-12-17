"""Kubernetes access through the kubectl command line.

kubectl is the interface Azure Pipelines itself uses in the Kubernetes
manifest and kubectl tasks, so the agent and the pipeline agree on what the
cluster sees.
"""

from __future__ import annotations

import json
import socket
import subprocess
import time
from typing import Callable, Sequence

from ..config import KubernetesSettings

Runner = Callable[..., subprocess.CompletedProcess]


class KubernetesError(RuntimeError):
    """Raised when a kubectl call fails."""


def _pod_ready(
    conditions: Sequence[dict], container_states: Sequence[dict]
) -> bool | None:
    """Return whether the pod is ready, or nothing when it is not known.

    A pod that has no condition yet and no container status is a pod the
    cluster has not reported on, and nothing is said about it.
    """
    for condition in conditions:
        if str(condition.get("type", "")) == "Ready":
            status = str(condition.get("status", ""))
            if status == "True":
                return True
            if status == "False":
                return False
    if container_states:
        return all(bool(container.get("ready")) for container in container_states)
    return None


def _not_ready_reason(conditions: Sequence[dict]) -> str:
    """Return why the pod is not ready, if the cluster says why."""
    for condition in conditions:
        if str(condition.get("type", "")) != "Ready":
            continue
        if str(condition.get("status", "")) != "False":
            continue
        reason = str(condition.get("reason", "")).strip()
        message = str(condition.get("message", "")).strip()
        return ": ".join(part for part in (reason, message) if part)
    return ""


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
        try:
            return self._runner(command, capture_output=True, text=True, check=False)
        except OSError as error:
            # The command line of the cluster is not on the machine. The
            # caller gets a failed call it can report, and not a trace.
            return subprocess.CompletedProcess(
                command, 127, "", f"{type(error).__name__}: {error}"
            )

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

    def port_forward(
        self,
        service: str,
        namespace: str,
        local_port: int = 8080,
        remote_port: int = 80,
        context: str = "",
    ) -> tuple[int, str]:
        """Open a tunnel to a service and return the process id and the reason.

        The tunnel is what makes the workload reachable on the machine of
        the developer, so the agent opens it itself and waits for the port
        to accept a connection. The reason is empty when the tunnel is
        open, and it says why when it is not.
        """
        command = ["kubectl"]
        if context:
            command += ["--context", context]
        command += [
            "port-forward",
            f"service/{service}",
            "-n",
            namespace,
            f"{local_port}:{remote_port}",
        ]
        try:
            process = subprocess.Popen(  # noqa: S603 - the command is built here
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
        except OSError as error:
            return 0, f"{type(error).__name__}: {error}"
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if process.poll() is not None:
                reason = ""
                if process.stderr is not None:
                    reason = process.stderr.read().strip()
                return 0, reason[:300] or "kubectl port-forward exited"
            try:
                with socket.create_connection(("127.0.0.1", local_port), timeout=1.0):
                    return process.pid, ""
            except OSError:
                time.sleep(0.5)
        process.terminate()
        return 0, "the tunnel did not open the port in time"

    def probe(        self, args: Sequence[str], context: str = "", namespace: str | None = None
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
            conditions = status.get("conditions") or []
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
                    # A pod that runs and is not ready keeps the rollout
                    # from finishing, so the agent has to see it.
                    "ready": _pod_ready(conditions, container_states),
                    "not_ready_reason": _not_ready_reason(conditions),
                }
            )
        return states

    def deployment_state(self, namespace: str, deployment: str) -> dict:
        """Return the rollout state of a deployment.

        The state of the pods does not tell whether the rollout finished.
        The deployment carries it: how many replicas were updated, how
        many are ready and how many the cluster cannot serve yet. A
        workload that is not rolled out is not a healthy workload, and the
        agent has to say so.
        """
        result = self._kubectl(
            ["get", "deployment", deployment, "-o", "json"], namespace=namespace
        )
        if result.returncode != 0:
            # A namespace without the deployment has no rollout to read.
            return {}
        try:
            payload = json.loads(result.stdout or "{}")
        except json.JSONDecodeError:
            return {}
        status = payload.get("status", {}) or {}
        spec = payload.get("spec", {}) or {}
        conditions = []
        for condition in status.get("conditions") or []:
            conditions.append(
                {
                    "type": str(condition.get("type", "")),
                    "status": str(condition.get("status", "")),
                    "reason": str(condition.get("reason", "")),
                    "message": str(condition.get("message", "")),
                }
            )
        return {
            "name": str(payload.get("metadata", {}).get("name", deployment)),
            "replicas": int(spec.get("replicas", 0) or 0),
            "updated_replicas": int(status.get("updatedReplicas", 0) or 0),
            "ready_replicas": int(status.get("readyReplicas", 0) or 0),
            "available_replicas": int(status.get("availableReplicas", 0) or 0),
            "unavailable_replicas": int(status.get("unavailableReplicas", 0) or 0),
            "conditions": conditions,
        }

    def secret_sync_times(self, namespace: str, selector: str | None = None) -> list[str]:
        """Return when the driver synced the secrets of the pods.

        The driver writes the time of its last sync into the status of the
        pod it serves, so a reader sees when the values of the vault were
        fetched. Nothing is returned when the driver says nothing.
        """
        stamps: list[str] = []
        for pod in self.get_pods(namespace, selector):
            status = pod.get("status", {}) or {}
            provider = status.get("secretProviderClassPodStatus") or {}
            stamp = provider.get("lastUpdatedRotationTime")
            if stamp:
                stamps.append(str(stamp))
        return stamps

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

    def secret_keys(self, namespace: str, name: str) -> list[str] | None:
        """Return the names of the keys a secret holds.

        Only the names are read. The values stay inside the cluster, so
        they are never printed and never leave the process. None means
        the cluster could not be read at all, and an empty list means
        the secret is not there.
        """
        template = "{{range $key, $_ := .data}}{{$key}}{{chr 10}}{{end}}"
        try:
            result = self._kubectl(
                ["get", "secret", name, "-o", f"go-template={template}"],
                namespace=namespace,
            )
        except OSError:
            # The cluster cannot be reached, so the secret cannot be
            # read. The names of the keys are still worth reporting.
            return None
        if result.returncode != 0:
            if "(notfound)" in (result.stderr or "").lower():
                # The secret is not there yet.
                return []
            # The cluster refused the read, so nothing is known.
            return None
        return [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]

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
