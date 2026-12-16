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


def key_vault_secret_name(service_name: str, alias: str) -> str:
    """Return the name of the secret the driver syncs one value into.

    The driver owns the secret it syncs, so a value that comes from the
    vault lands in a secret of its own and never in the secret the
    operator fills in.
    """
    suffix = alias.lower().replace("_", "-")
    return f"{service_name}-vault-{suffix}"


def key_vault_class_name(service_name: str, alias: str) -> str:
    """Return the name of the SecretProviderClass of one value."""
    suffix = alias.lower().replace("_", "-")
    return f"{service_name}-vault-{suffix}"


def service_account_name(service_name: str) -> str:
    """Return the name of the service account the workload runs as.

    A workload identity needs a service account of its own. The token
    of the pod carries the name of it, and the federated credential of
    the identity accepts that name and nothing else, so the two have to
    be named the same way on both sides.
    """
    return f"{service_name}-identity"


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
    references = {
        reference.name: reference for reference in request.key_vault_references
    }
    environment = [{"name": "PORT", "value": str(port)}]
    if stack.startup_values:
        secret = startup_secret_name(name)
        for key in stack.startup_values:
            reference = references.get(key)
            if reference is None:
                environment.append(
                    {
                        "name": key,
                        "valueFrom": {
                            "secretKeyRef": {
                                "name": secret,
                                "key": key,
                                "optional": True,
                            }
                        },
                    }
                )
                continue
            # The value lives in the vault and the driver syncs it, so
            # the workload reads it from the synced secret and the value
            # never reaches the operator.
            alias = reference.alias()
            environment.append(
                {
                    "name": key,
                    "valueFrom": {
                        "secretKeyRef": {
                            "name": key_vault_secret_name(name, alias),
                            "key": alias,
                            "optional": True,
                        }
                    },
                }
            )

    # The workload identity reads the vault for the driver, and the pod
    # names the identity it uses.
    pod_annotations: dict[str, str] = {}
    if references:
        pod_annotations["azure.workload.identity/use"] = "true"
    for reference in references.values():
        if reference.client_id:
            pod_annotations["azure.workload.identity/client-id"] = (
                reference.client_id
            )
        if reference.tenant_id:
            pod_annotations["azure.workload.identity/tenant-id"] = (
                reference.tenant_id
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
                "metadata": {"labels": labels, "annotations": pod_annotations},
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

    if references:
        # The pod runs as the service account of the identity. The
        # webhook of the workload identity adds the token of it, and the
        # token of the default service account is not needed.
        pod_spec = deployment["spec"]["template"]["spec"]
        pod_spec["serviceAccountName"] = service_account_name(name)
        pod_spec["automountServiceAccountToken"] = False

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

    if request.key_vault_references:
        # The pod runs as a service account of its own, because the token
        # of the pod carries the name of it and the federated credential
        # of the identity accepts that name and nothing else.
        manifests["k8s/service-account.yaml"] = _dump(
            {
                "apiVersion": "v1",
                "kind": "ServiceAccount",
                "metadata": {
                    "name": service_account_name(name),
                    "namespace": namespace,
                    "labels": labels,
                    "annotations": {"azure.workload.identity/use": "true"},
                },
            }
        )
        # The Key Vault CSI driver reads the vault and syncs the secret
        # into the namespace. The value never passes through the agent.
        documents = []
        for reference in request.key_vault_references:
            alias = reference.alias()
            parameters = {
                "vaultName": reference.vault_name(),
                "objectName": reference.secret_name,
                "objectType": "secret",
                "useWorkloadIdentity": "true",
            }
            if reference.version:
                parameters["objectVersion"] = reference.version
            if reference.client_id:
                parameters["clientId"] = reference.client_id
            if reference.tenant_id:
                parameters["tenantId"] = reference.tenant_id
            documents.append(
                {
                    "apiVersion": "secrets-store.csi.x-k8s.io/v1",
                    "kind": "SecretProviderClass",
                    "metadata": {
                        "name": key_vault_class_name(name, alias),
                        "namespace": namespace,
                        "labels": labels,
                        "annotations": {"azure.workload.identity/use": "true"},
                    },
                    "spec": {
                        "provider": "azure",
                        "parameters": parameters,
                        "secretObjects": [
                            {
                                "secretName": key_vault_secret_name(name, alias),
                                "secretLabel": {"app": name},
                                "objectAlias": alias,
                            }
                        ],
                    },
                }
            )
        manifests["k8s/key-vault.yaml"] = "---\n".join(
            _dump(document) for document in documents
        )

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
