"""Builders for Azure DevOps service connection payloads.

The payload shape belongs to Azure DevOps, not to this project. Each builder
produces the document the service endpoint create endpoint expects, and every
secret arrives as a value the caller already read, so no credential is ever
placed on a command line.

The organization publishes the exact schema of every connection type through
its service endpoint types endpoint. The builders here match that schema, and
the validation helpers compare a payload against the live descriptor so a
mismatch is reported instead of guessed at.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import yaml

# Input descriptor ids whose value is a secret. They are replaced before a
# payload is printed or written to a log.
CONFIDENTIAL_PARAMETERS = frozenset(
    {
        "password",
        "apitoken",
        "token",
        "kubeconfig",
        "clientsecret",
        "clientsecretvalue",
        "accesstoken",
    }
)


def docker_registry_endpoint(
    *,
    name: str,
    url: str,
    username: str,
    password: str,
    registry_type: str = "ACR",
) -> dict[str, Any]:
    """Payload for a container registry connection.

    An Azure Container Registry is addressed by its login server, and the
    registry name doubles as the user name.
    """
    return {
        "type": "dockerregistry",
        "name": name,
        "url": url,
        "authorization": {
            "scheme": "UsernamePassword",
            "parameters": {"username": username, "password": password},
        },
        "data": {"registryType": registry_type},
        "isShared": False,
        "isReady": True,
    }


def kubernetes_endpoint(
    *,
    name: str,
    cluster_url: str,
    namespace: str,
    kubeconfig: str,
    context: str = "",
    accept_untrusted_certs: bool = False,
    skip_certificate_validation: bool = False,
) -> dict[str, Any]:
    """Payload for a Kubernetes connection that authenticates with a kubeconfig."""
    encoded = base64.b64encode(kubeconfig.encode("utf-8")).decode("ascii")
    return {
        "type": "kubernetes",
        "name": name,
        "url": cluster_url,
        "authorization": {
            "scheme": "None",
            "parameters": {"kubeconfig": encoded},
        },
        "data": {
            "clusterUrl": cluster_url,
            "namespace": namespace,
            "context": context,
            "k8sEndpoint": encoded,
            "acceptUntrustedCerts": accept_untrusted_certs,
            "skipCertificateValidation": skip_certificate_validation,
        },
        "isShared": False,
        "isReady": True,
    }


def bitbucket_endpoint(
    *,
    name: str,
    email: str,
    api_token: str,
    username: str = "",
) -> dict[str, Any]:
    """Payload for a Bitbucket Cloud connection.

    Azure DevOps accepts an Atlassian account email address together with an
    API token, which keeps the browser based OAuth consent out of the setup.
    """
    return {
        "type": "bitbucket",
        "name": name,
        "url": "https://bitbucket.org",
        "authorization": {
            "scheme": "UsernamePassword",
            "parameters": {"username": email or username, "password": api_token},
        },
        "data": {},
        "isShared": False,
        "isReady": True,
    }


def read_kubeconfig(path: str) -> tuple[str, str, str]:
    """Return the kubeconfig text, the cluster URL and the current context.

    The cluster URL is read from the current context so the connection points
    at the cluster the operator actually selected.
    """
    content = Path(path).expanduser().read_text(encoding="utf-8")
    parsed = yaml.safe_load(content) or {}
    context_name = str(parsed.get("current-context", ""))
    cluster_url = ""
    for context in parsed.get("contexts", []) or []:
        if context.get("name") != context_name:
            continue
        cluster = (context.get("context") or {}).get("cluster", "")
        for entry in parsed.get("clusters", []) or []:
            if entry.get("name") == cluster:
                cluster_url = str((entry.get("cluster") or {}).get("server", ""))
                break
        break
    return content, cluster_url, context_name


def type_descriptor(
    descriptors: list[dict[str, Any]], type_name: str
) -> dict[str, Any] | None:
    """Return the descriptor of one service endpoint type."""
    for descriptor in descriptors:
        if descriptor.get("name") == type_name:
            return descriptor
    return None


def scheme_requirements(scheme: dict[str, Any]) -> list[str]:
    """List the input descriptor ids one authentication scheme requires."""
    required: list[str] = []
    for item in scheme.get("inputDescriptors", []) or []:
        validation = item.get("validation") or {}
        if validation.get("isRequired"):
            identifier = str(item.get("id", ""))
            if identifier and identifier not in required:
                required.append(identifier)
    return required


def required_parameters(descriptor: dict[str, Any], scheme: str = "") -> list[str]:
    """List the input descriptor ids a connection type requires.

    The organization is the authority on these names, so they are read from
    the live descriptor instead of being hard coded.
    """
    required: list[str] = []
    for candidate in descriptor.get("authenticationSchemes", []) or []:
        if scheme and candidate.get("scheme") != scheme:
            continue
        for identifier in scheme_requirements(candidate):
            if identifier not in required:
                required.append(identifier)
    return required


def missing_parameters(
    endpoint: dict[str, Any], descriptor: dict[str, Any], scheme: str = ""
) -> list[str]:
    """List the required parameters the payload does not provide."""
    provided = set((endpoint.get("authorization") or {}).get("parameters") or {})
    return [name for name in required_parameters(descriptor, scheme) if name not in provided]


def redact_endpoint(endpoint: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a payload with every secret replaced by a marker."""
    copy = dict(endpoint)
    authorization = dict(copy.get("authorization") or {})
    parameters = dict(authorization.get("parameters") or {})
    for key, value in list(parameters.items()):
        if key.lower() in CONFIDENTIAL_PARAMETERS and value:
            parameters[key] = "***redacted***"
    authorization["parameters"] = parameters
    copy["authorization"] = authorization
    data = dict(copy.get("data") or {})
    for key in ("k8sEndpoint", "kubeconfig"):
        if data.get(key):
            data[key] = "***redacted***"
    copy["data"] = data
    return copy
