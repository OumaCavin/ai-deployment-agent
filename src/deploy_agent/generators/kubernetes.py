"""Kubernetes manifest generation."""

from __future__ import annotations

import yaml

from ..models import DeploymentRequest, StackSpec


class _PlainDumper(yaml.SafeDumper):
    """A dumper that never emits anchors or aliases.

    The manifests are published for review, and a repeated label should read
    as a repeated label rather than as a YAML anchor.
    """

    def ignore_aliases(self, data: object) -> bool:
        return True


def _dump(document: dict) -> str:
    return yaml.dump(
        document,
        Dumper=_PlainDumper,
        sort_keys=False,
        default_flow_style=False,
    )


def startup_secret_name(service_name: str) -> str:
    """Return the name of the secret that holds the startup values.

    The values an application reads before it serves belong in a secret
    of the namespace, and the workload names the secret instead of
    carrying the values.
    """
    return f"{service_name}-values"


def render_manifests(
    request: DeploymentRequest,
    stack: StackSpec,
    image_repository: str,
    image_tag: str,
) -> dict[str, str]:
    """Render deployment, service and ingress manifests.

    The image reference carries the registry host when one is configured, so
    the cluster pulls the image that the pipeline pushed. Without a registry
    the reference stays bare, which is what a local cluster that loads the
    image into its nodes expects.
    """
    name = request.service_name
    namespace = request.namespace
    port = stack.port
    # A repository that serves a health route is probed on that route. A
    # repository that serves none is probed on the port, because a path it
    # does not answer would keep the pod from ever becoming ready.
    probe = (
        {"httpGet": {"path": stack.health_path, "port": port}}
        if stack.health_path
        else {"tcpSocket": {"port": port}}
    )
    labels = {"app": name}
    image = f"{image_repository}:{image_tag}"
    if request.image_registry:
        image = f"{request.image_registry.rstrip('/')}/{image_repository}:{image_tag}"

    # The values the application reads before it serves come from a
    # secret of the namespace. The secret is created by the operator, so
    # the key is optional: a workload that starts without the value
    # reports the missing value itself, which is clearer than a
    # workload that never starts.
    environment = [{"name": "PORT", "value": str(port)}]
    if stack.startup_values:
        secret = startup_secret_name(name)
        environment.extend(
            {
                "name": key,
                "valueFrom": {
                    "secretKeyRef": {"name": secret, "key": key, "optional": True}
                },
            }
            for key in stack.startup_values
        )

    deployment = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": labels,
        },
        "spec": {
            "replicas": 2,
            "selector": {"matchLabels": labels},
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    "containers": [
                        {
                            "name": name,
                            "image": image,
                            "imagePullPolicy": "IfNotPresent",
                            "ports": [{"containerPort": port}],
                            "env": environment,
                            "readinessProbe": {
                                **probe,
                                "initialDelaySeconds": 5,
                                "periodSeconds": 10,
                                "timeoutSeconds": 3,
                                "failureThreshold": 3,
                            },
                            "livenessProbe": {
                                **probe,
                                "initialDelaySeconds": 15,
                                "periodSeconds": 20,
                                "timeoutSeconds": 3,
                                "failureThreshold": 3,
                            },
                            "resources": {
                                "requests": {"cpu": "100m", "memory": "256Mi"},
                                "limits": {"memory": "512Mi"},
                            },
                        }
                    ]
                },
            },
        },
    }

    service = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": name, "namespace": namespace, "labels": labels},
        "spec": {
            "type": "ClusterIP",
            "selector": labels,
            "ports": [{"port": 80, "targetPort": port, "protocol": "TCP"}],
        },
    }

    manifests = {
        "k8s/deployment.yaml": _dump(deployment),
        "k8s/service.yaml": _dump(service),
    }

    if request.live_url_host:
        ingress = {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "Ingress",
            "metadata": {
                "name": name,
                "namespace": namespace,
                "labels": labels,
                "annotations": {"nginx.ingress.kubernetes.io/ssl-redirect": "false"},
            },
            "spec": {
                "ingressClassName": "nginx",
                "rules": [
                    {
                        "host": request.live_url_host,
                        "http": {
                            "paths": [
                                {
                                    "path": "/",
                                    "pathType": "Prefix",
                                    "backend": {
                                        "service": {
                                            "name": name,
                                            "port": {"number": 80},
                                        }
                                    },
                                }
                            ]
                        },
                    }
                ],
            },
        }
        manifests["k8s/ingress.yaml"] = _dump(ingress)

    return manifests
