"""Tests for the Azure DevOps service connection builders."""

from __future__ import annotations

import base64

from deploy_agent.integrations.service_connections import (
    bitbucket_endpoint,
    docker_registry_endpoint,
    kubernetes_endpoint,
    missing_parameters,
    read_kubeconfig,
    redact_endpoint,
    required_parameters,
    scheme_requirements,
    type_descriptor,
)

KUBECONFIG = """apiVersion: v1
kind: Config
current-context: kind-deploy-agent
clusters:
  - name: kind-deploy-agent
    cluster:
      server: https://127.0.0.1:6443
contexts:
  - name: kind-deploy-agent
    context:
      cluster: kind-deploy-agent
      user: kind-deploy-agent
"""


def test_docker_registry_endpoint_carries_the_login_server():
    endpoint = docker_registry_endpoint(
        name="acr-service-connection",
        url="https://acrhelloworld.azurecr.io",
        username="acrhelloworld",
        password="secret-value",
    )

    assert endpoint["type"] == "dockerregistry"
    assert endpoint["name"] == "acr-service-connection"
    assert endpoint["url"] == "https://acrhelloworld.azurecr.io"
    assert endpoint["authorization"]["scheme"] == "UsernamePassword"
    assert endpoint["authorization"]["parameters"]["username"] == "acrhelloworld"
    assert endpoint["data"]["registryType"] == "ACR"


def test_kubernetes_endpoint_encodes_the_kubeconfig():
    endpoint = kubernetes_endpoint(
        name="kubernetes-service-connection",
        cluster_url="https://127.0.0.1:6443",
        namespace="apps",
        kubeconfig=KUBECONFIG,
        context="kind-deploy-agent",
    )

    assert endpoint["type"] == "kubernetes"
    assert endpoint["data"]["namespace"] == "apps"
    assert endpoint["data"]["clusterUrl"] == "https://127.0.0.1:6443"
    encoded = base64.b64encode(KUBECONFIG.encode()).decode()
    assert endpoint["authorization"]["parameters"]["kubeconfig"] == encoded
    assert endpoint["data"]["k8sEndpoint"] == encoded


def test_bitbucket_endpoint_uses_the_account_email():
    endpoint = bitbucket_endpoint(
        name="bitbucket-cloud",
        email="cavin.otieno012@gmail.com",
        api_token="secret-value",
    )

    assert endpoint["type"] == "bitbucket"
    assert endpoint["url"] == "https://bitbucket.org"
    assert endpoint["authorization"]["parameters"]["username"] == "cavin.otieno012@gmail.com"
    assert endpoint["authorization"]["parameters"]["password"] == "secret-value"


def test_redact_endpoint_hides_every_secret():
    endpoint = kubernetes_endpoint(
        name="kubernetes-service-connection",
        cluster_url="https://127.0.0.1:6443",
        namespace="apps",
        kubeconfig=KUBECONFIG,
    )
    endpoint["authorization"]["parameters"]["password"] = "secret-value"

    redacted = redact_endpoint(endpoint)

    assert redacted["authorization"]["parameters"]["password"] == "***redacted***"
    assert redacted["authorization"]["parameters"]["kubeconfig"] == "***redacted***"
    assert redacted["data"]["k8sEndpoint"] == "***redacted***"
    assert "secret-value" not in str(redacted)
    assert KUBECONFIG not in str(redacted)


def test_read_kubeconfig_returns_the_cluster_url_and_context(tmp_path):
    path = tmp_path / "kubeconfig"
    path.write_text(KUBECONFIG, encoding="utf-8")

    content, cluster_url, context = read_kubeconfig(str(path))

    assert content == KUBECONFIG
    assert cluster_url == "https://127.0.0.1:6443"
    assert context == "kind-deploy-agent"


def test_required_parameters_come_from_the_live_descriptor():
    descriptor = {
        "name": "dockerregistry",
        "authenticationSchemes": [
            {
                "scheme": "UsernamePassword",
                "inputDescriptors": [
                    {"id": "username", "validation": {"isRequired": True}},
                    {"id": "password", "validation": {"isRequired": True}},
                ],
            }
        ],
    }

    assert required_parameters(descriptor) == ["username", "password"]
    assert required_parameters(descriptor, "UsernamePassword") == ["username", "password"]
    assert required_parameters(descriptor, "OtherScheme") == []
    assert scheme_requirements(descriptor["authenticationSchemes"][0]) == ["username", "password"]


def test_missing_parameters_reports_what_the_payload_lacks():
    descriptor = {
        "name": "dockerregistry",
        "authenticationSchemes": [
            {
                "scheme": "UsernamePassword",
                "inputDescriptors": [
                    {"id": "username", "validation": {"isRequired": True}},
                    {"id": "password", "validation": {"isRequired": True}},
                ],
            }
        ],
    }
    endpoint = {"authorization": {"scheme": "UsernamePassword", "parameters": {"username": "acrhello"}}}

    assert missing_parameters(endpoint, descriptor, "UsernamePassword") == ["password"]


def test_type_descriptor_finds_the_requested_type():
    descriptors = [{"name": "bitbucket"}, {"name": "kubernetes"}]

    assert type_descriptor(descriptors, "kubernetes") == {"name": "kubernetes"}
    assert type_descriptor(descriptors, "dockerregistry") is None
