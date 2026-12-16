"""Tests for the Azure identity of the workload.

The agent creates the objects a workload identity needs: the managed
identity, the federated credential that makes it trust the cluster, and
the role that lets it read the vault. Every object is written with a
call that creates or reads, so the step can run again without changing
what is already there.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from deploy_agent.api import create_app

from deploy_agent import cli
from deploy_agent import orchestrator as orchestrator_module
from deploy_agent.config import AzureIdentitySettings, Settings
from deploy_agent.deployments import DeploymentLedger
from deploy_agent.errors import ConfigurationError
from deploy_agent.integrations.azure_identity import (
    KEY_VAULT_SECRETS_USER,
    AzureIdentityClient,
    AzureIdentityError,
)
from deploy_agent.models import (
    DeploymentRequest,
    KeyVaultReference,
    RepositoryRef,
)
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog

from conftest import FakeKubernetes

ISSUER = "https://oidc.westeurope.azmk8s.com/tenant/tenant-1/"
CLIENT_ID = "11111111-2222-3333-4444-555555555555"
PRINCIPAL_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
SECRET = "the-secret-of-the-credential"


class FakeArm:
    """A fake Azure Resource Manager that records what was written."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.token_body = ""
        self.issuer = ISSUER

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            body: dict = {}
            if request.content:
                try:
                    body = json.loads(request.content)
                except ValueError:
                    body = {}
            if url.endswith("/oauth2/v2.0/token"):
                self.token_body = request.content.decode()
                return httpx.Response(200, json={"access_token": "token-1"})
            self.calls.append((request.method, url, body))
            if request.method == "GET" and "/managedClusters/" in url:
                return httpx.Response(
                    200,
                    json={
                        "id": "cluster-1",
                        "location": "westeurope",
                        "properties": {
                            "oidcIssuerProfile": {"issuerURL": self.issuer}
                        },
                    },
                )
            if request.method == "GET" and "/providers/Microsoft.KeyVault/vaults" in url:
                return httpx.Response(
                    200,
                    json={
                        "value": [
                            {
                                "id": (
                                    "/subscriptions/sub-1/resourceGroups/rg-1/providers"
                                    "/Microsoft.KeyVault/vaults/tour-vault"
                                ),
                                "name": "tour-vault",
                                "location": "westeurope",
                            }
                        ]
                    },
                )
            if request.method == "PUT" and "userAssignedIdentities" in url:
                return httpx.Response(
                    200,
                    json={
                        "id": (
                            "/subscriptions/sub-1/resourceGroups/rg-1/providers"
                            "/Microsoft.ManagedIdentity/userAssignedIdentities"
                            "/tour-identity"
                        ),
                        "name": "tour-identity",
                        "location": "westeurope",
                        "properties": {
                            "clientId": CLIENT_ID,
                            "principalId": PRINCIPAL_ID,
                            "tenantId": "tenant-1",
                        },
                    },
                )
            if request.method == "PUT" and "federatedIdentityCredentials" in url:
                return httpx.Response(
                    200, json={"name": "credential", "properties": body.get("properties", {})}
                )
            if request.method == "PUT" and "roleAssignments" in url:
                return httpx.Response(
                    200, json={"name": "assignment", "properties": body.get("properties", {})}
                )
            return httpx.Response(404, json={"error": {"message": url}})

        return httpx.MockTransport(handler)

    def writes(self) -> list[str]:
        """Return the addresses of the calls that wrote something."""
        return [
            url
            for method, url, _ in self.calls
            if method == "PUT"
        ]


def _settings() -> AzureIdentitySettings:
    return AzureIdentitySettings(
        tenant_id="tenant-1",
        client_id="client-1",
        client_secret=SECRET,
        subscription_id="sub-1",
        resource_group="rg-1",
        cluster_name="cluster-1",
    )


def _client(arm: FakeArm) -> AzureIdentityClient:
    return AzureIdentityClient(
        _settings(), client=httpx.Client(transport=arm.transport())
    )


def _agent(tmp_path, identity=None) -> DeploymentAgent:
    settings = Settings.from_env()
    return DeploymentAgent(
        settings,
        kube=FakeKubernetes(),
        audit=AuditLog(path=tmp_path / "audit" / "agent.log"),
        ledger=DeploymentLedger(str(tmp_path / "state" / "deployments.jsonl")),
        identity=identity,
    )


@pytest.fixture()
def tour_app(tmp_path: Path) -> Path:
    """An application that reads one value before it serves."""
    root = tmp_path / "tour"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps(
            {
                "name": "tour",
                "version": "1.0.0",
                "scripts": {"start": "node server.js"},
                "dependencies": {"express": "^4.18.0"},
            }
        ),
        encoding="utf-8",
    )
    (root / "server.js").write_text(
        "const express = require('express');\n"
        "const stripe = process.env.STRIPE_SECRET_KEY;\n"
        "app.listen(process.env.PORT || 3000);\n",
        encoding="utf-8",
    )
    return root


def _request(folder: Path) -> DeploymentRequest:
    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(folder), branch="main"),
        service_name="tour",
        namespace="apps-tour",
        target="cloud",
        key_vault_references=[
            KeyVaultReference(
                name="STRIPE_SECRET_KEY",
                vault_uri="https://tour-vault.vault.azure.net",
                secret_name="stripe-secret",
            )
        ],
    )


def test_the_credential_of_the_agent_travels_in_the_body_of_the_token_request():
    """The secret never reaches the address of a request."""
    arm = FakeArm()

    _client(arm).cluster()

    assert "client_secret=" + SECRET in arm.token_body
    assert SECRET not in arm.calls[0][1]


def test_a_cluster_that_signs_no_token_is_named():
    """A cluster without an issuer cannot be trusted by an identity."""
    arm = FakeArm()
    arm.issuer = ""

    with pytest.raises(AzureIdentityError) as failure:
        _client(arm).oidc_issuer()

    assert "OIDC" in str(failure.value)


def test_the_identity_is_written_with_a_call_that_creates_or_reads():
    arm = FakeArm()

    identity = _client(arm).ensure_managed_identity("tour-identity", "westeurope")

    assert identity["properties"]["clientId"] == CLIENT_ID
    method, url, body = arm.calls[-1]
    assert method == "PUT"
    assert "userAssignedIdentities/tour-identity" in url
    assert body["location"] == "westeurope"


def test_the_federated_credential_names_the_issuer_and_the_subject():
    arm = FakeArm()

    _client(arm).ensure_federated_credential(
        "/identities/tour-identity",
        "tour-identity-apps",
        ISSUER,
        "system:serviceaccount:apps:tour",
    )

    method, url, body = arm.calls[-1]
    assert method == "PUT"
    assert "federatedIdentityCredentials/tour-identity-apps" in url
    assert body["properties"]["issuer"] == ISSUER
    assert body["properties"]["subject"] == "system:serviceaccount:apps:tour"
    assert body["properties"]["audience"] == ["api://AzureADTokenExchange"]


def test_the_role_is_the_one_that_reads_the_secrets_and_nothing_else():
    arm = FakeArm()

    _client(arm).ensure_role_assignment(
        PRINCIPAL_ID, "/subscriptions/sub-1/vaults/tour-vault"
    )

    method, url, body = arm.calls[-1]
    assert method == "PUT"
    assert "/roleAssignments/" in url
    assert body["properties"]["roleDefinitionId"].endswith(KEY_VAULT_SECRETS_USER)
    assert body["properties"]["scope"] == "/subscriptions/sub-1/vaults/tour-vault"


def test_the_role_keeps_the_same_name_when_the_step_runs_again():
    arm = FakeArm()

    _client(arm).ensure_role_assignment(PRINCIPAL_ID, "/vaults/tour-vault")
    first = arm.calls[-1][1]
    _client(arm).ensure_role_assignment(PRINCIPAL_ID, "/vaults/tour-vault")
    second = arm.calls[-1][1]

    assert first == second


def test_the_step_creates_the_identity_the_credential_and_the_role(tmp_path, tour_app):
    arm = FakeArm()
    agent = _agent(tmp_path, _client(arm))
    plan = agent.plan(_request(tour_app))

    result = agent.prepare_workload_identity(plan, "Cavin")

    assert result["identity_name"] == "tour-identity"
    assert result["client_id"] == CLIENT_ID
    assert result["service_account"] == "tour-identity"
    assert result["namespace"] == "apps-tour"
    assert result["subject"] == "system:serviceaccount:apps-tour:tour-identity"
    assert result["vaults"] == ["tour-vault"]
    assert result["role"] == "Key Vault Secrets User"
    writes = arm.writes()
    assert any("userAssignedIdentities/tour-identity" in url for url in writes)
    assert any(
        "federatedIdentityCredentials/tour-identity-apps-tour" in url
        for url in writes
    )
    assert any("/roleAssignments/" in url for url in writes)


def test_the_plan_names_the_identity_after_the_step(tmp_path, tour_app):
    arm = FakeArm()
    agent = _agent(tmp_path, _client(arm))
    plan = agent.plan(_request(tour_app))

    agent.prepare_workload_identity(plan, "Cavin")

    assert plan.key_vault_references[0].client_id == CLIENT_ID
    assert plan.key_vault_references[0].tenant_id == "tenant-1"
    assert plan.workload_identity is not None
    assert plan.workload_identity.service_account == "tour-identity"
    deployment = yaml.safe_load(plan.artifacts.manifests["k8s/deployment.yaml"])
    spec = deployment["spec"]["template"]["spec"]
    assert spec["serviceAccountName"] == "tour-identity"
    annotations = deployment["spec"]["template"]["metadata"]["annotations"]
    assert annotations["azure.workload.identity/client-id"] == CLIENT_ID
    account = yaml.safe_load(plan.artifacts.manifests["k8s/service-account.yaml"])
    assert account["kind"] == "ServiceAccount"
    assert account["metadata"]["name"] == "tour-identity"
    assert account["metadata"]["namespace"] == "apps-tour"


def test_the_trail_of_the_step_carries_no_secret(tmp_path, tour_app):
    arm = FakeArm()
    agent = _agent(tmp_path, _client(arm))
    plan = agent.plan(_request(tour_app))

    agent.prepare_workload_identity(plan, "Cavin")

    trail = (tmp_path / "audit" / "agent.log").read_text(encoding="utf-8")
    assert "identity.prepared" in trail
    assert SECRET not in trail
    assert CLIENT_ID in trail


def test_the_step_waits_for_its_own_approval(tmp_path, tour_app):
    arm = FakeArm()
    agent = _agent(tmp_path, _client(arm))
    plan = agent.plan(_request(tour_app))

    with pytest.raises(PermissionError):
        agent.prepare_workload_identity(plan, "")


def test_the_step_belongs_to_the_cloud_path(tmp_path, tour_app):
    arm = FakeArm()
    agent = _agent(tmp_path, _client(arm))
    plan = agent.plan(_request(tour_app))
    plan.request = plan.request.model_copy(update={"target": "local"})

    with pytest.raises(ConfigurationError):
        agent.prepare_workload_identity(plan, "Cavin")


def test_a_plan_without_a_vault_value_needs_no_identity(tmp_path, tour_app):
    arm = FakeArm()
    agent = _agent(tmp_path, _client(arm))
    plan = agent.plan(_request(tour_app))
    plan.key_vault_references = []
    plan.request = plan.request.model_copy(update={"key_vault_references": []})

    with pytest.raises(ValueError):
        agent.prepare_workload_identity(plan, "Cavin")


def test_the_findings_of_the_plan_are_read_again(tmp_path, tour_app):
    """The step answers the findings it resolves."""
    arm = FakeArm()
    agent = _agent(tmp_path, _client(arm))
    plan = agent.plan(_request(tour_app))

    agent.prepare_workload_identity(plan, "Cavin")

    assert not any(
        "names no client id" in finding for finding in plan.findings
    )


def test_a_value_the_detector_could_not_see_is_named_in_the_plan(tmp_path, tour_app):
    """A reference names a value the application reads, so the workload reads it."""
    arm = FakeArm()
    agent = _agent(tmp_path, _client(arm))
    request = _request(tour_app).model_copy(
        update={
            "key_vault_references": [
                KeyVaultReference(
                    name="RESEND_API_KEY",
                    vault_uri="https://tour-vault.vault.azure.net",
                    secret_name="resend-secret",
                )
            ]
        }
    )
    plan = agent.plan(request)

    agent.prepare_workload_identity(plan, "Cavin")

    assert "RESEND_API_KEY" in plan.stack.startup_values
    assert any(
        "the values that live in Azure Key Vault: RESEND_API_KEY" in line
        for line in plan.stack.evidence
    )
    deployment = yaml.safe_load(plan.artifacts.manifests["k8s/deployment.yaml"])
    environment = deployment["spec"]["template"]["spec"]["containers"][0]["env"]
    names = [entry["name"] for entry in environment]
    assert "RESEND_API_KEY" in names


def test_the_step_runs_again_without_changing_what_is_there(tmp_path, tour_app):
    arm = FakeArm()
    agent = _agent(tmp_path, _client(arm))
    plan = agent.plan(_request(tour_app))

    agent.prepare_workload_identity(plan, "Cavin")
    first = arm.writes()
    agent.prepare_workload_identity(plan, "Cavin")
    second = arm.writes()[len(first):]

    assert first == second


def test_the_credential_of_the_agent_is_not_configured(tmp_path, tour_app):
    agent = _agent(tmp_path)
    plan = agent.plan(_request(tour_app))

    with pytest.raises(ConfigurationError) as failure:
        agent.prepare_workload_identity(plan, "Cavin")

    assert "AZURE_TENANT_ID" in failure.value.hint


def test_the_command_names_the_objects_and_writes_nothing(tmp_path, tour_app, capsys):
    """A dry run touches nothing and names everything."""
    agent = _agent(tmp_path)
    plan = agent.plan(_request(tour_app))
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan.model_dump()), encoding="utf-8")
    before = path.read_text(encoding="utf-8")

    code = cli.main(["azure-identity", "--plan", str(path), "--dry-run"])

    assert code == 0
    printed = capsys.readouterr().out
    assert "tour-identity" in printed
    assert "system:serviceaccount:apps-tour:tour-identity" in printed
    assert "tour-vault" in printed
    assert path.read_text(encoding="utf-8") == before


def test_the_command_waits_for_the_approver(tmp_path, tour_app, capsys):
    agent = _agent(tmp_path)
    plan = agent.plan(_request(tour_app))
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan.model_dump()), encoding="utf-8")

    code = cli.main(["azure-identity", "--plan", str(path)])

    assert code == 2
    assert "approved" in capsys.readouterr().err


def test_the_command_writes_the_plan_again(tmp_path, tour_app, monkeypatch, capsys):
    arm = FakeArm()
    monkeypatch.setenv("AZURE_TENANT_ID", "tenant-1")
    monkeypatch.setenv("AZURE_CLIENT_ID", "client-1")
    monkeypatch.setenv("AZURE_CLIENT_SECRET", SECRET)
    monkeypatch.setenv("AZURE_SUBSCRIPTION_ID", "sub-1")
    monkeypatch.setenv("AZURE_RESOURCE_GROUP", "rg-1")
    monkeypatch.setenv("AZURE_CLUSTER_NAME", "cluster-1")
    monkeypatch.setattr(
        orchestrator_module,
        "AzureIdentityClient",
        lambda settings: AzureIdentityClient(
            settings, client=httpx.Client(transport=arm.transport())
        ),
    )
    agent = _agent(tmp_path)
    plan = agent.plan(_request(tour_app))
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan.model_dump()), encoding="utf-8")

    code = cli.main(["azure-identity", "--plan", str(path), "--approver", "Cavin"])

    assert code == 0
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["workload_identity"]["client_id"] == CLIENT_ID
    assert "k8s/service-account.yaml" in written["artifacts"]["manifests"]
    assert SECRET not in capsys.readouterr().out


def test_the_portal_answers_the_step(tmp_path, tour_app):
    arm = FakeArm()
    agent = _agent(tmp_path, _client(arm))
    app = create_app(Settings.from_env(), agent)
    plan = agent.plan(_request(tour_app))
    app.state.plans[plan.id] = plan
    client = TestClient(app)

    answer = client.post(
        "/api/plans/" + plan.id + "/azure-identity",
        json={"approver": "Cavin"},
    )

    assert answer.status_code == 200
    body = answer.json()
    assert body["identity_name"] == "tour-identity"
    assert body["client_id"] == CLIENT_ID
    assert body["service_account"] == "tour-identity"
    assert SECRET not in answer.text


def test_the_portal_answers_a_refusal_as_a_package(tmp_path, tour_app):
    arm = FakeArm()
    agent = _agent(tmp_path, _client(arm))
    app = create_app(Settings.from_env(), agent)
    plan = agent.plan(_request(tour_app))
    app.state.plans[plan.id] = plan
    client = TestClient(app)

    answer = client.post(
        "/api/plans/" + plan.id + "/azure-identity",
        json={"approver": ""},
    )

    assert answer.status_code == 403
    body = answer.json()
    assert body["error"]["kind"] == "approval"
    assert "approved" in body["error"]["reason"]


def test_the_portal_offers_the_identity_of_the_vault(tmp_path):
    """The panel appears when the plan names a value that lives in the vault."""
    from portal_harness import run_portal

    try:
        output = run_portal(
            tmp_path,
            """
        globalThis.responses["/api/plans"] = {
          body: {
            id: "plan1",
            request: {
              target: "cloud",
              service_name: "tour",
              namespace: "apps-tour",
            },
            stack: {
              language: "node",
              startup_values: ["STRIPE_SECRET_KEY"],
              evidence: [],
            },
            findings: [],
            key_vault_references: [
              {
                name: "STRIPE_SECRET_KEY",
                vault_uri: "https://tour-vault.vault.azure.net",
                secret_name: "stripe-secret",
              },
            ],
          },
        };
        globalThis.responses["/api/plans/plan1/azure-identity"] = {
          body: {
            identity_name: "tour-identity",
            client_id: "11111111-2222-3333-4444-555555555555",
            service_account: "tour-identity",
            namespace: "apps-tour",
            subject: "system:serviceaccount:apps-tour:tour-identity",
            issuer: "https://oidc.westeurope.azmk8s.com/tenant/tenant-1/",
            vaults: ["tour-vault"],
          },
        };
        await globalThis.elements["plan-form"].listeners.submit[0]({
          preventDefault: function () {},
        });
        const button = globalThis.elements["identity-button"];
        globalThis.elements["identity-approver"].value = "Cavin";
        await button.listeners.click[0]();
        const calls = globalThis.calls.filter(function (call) {
          return call.url === "/api/plans/plan1/azure-identity";
        });
        console.log(JSON.stringify({
          hidden: globalThis.elements["identity-box"].hidden,
          body: calls[0].body,
          note: globalThis.elements["identity-note"].textContent,
        }));
        """,
        )
    except RuntimeError:
        pytest.skip("node is not installed")

    report = json.loads(output)
    assert report["hidden"] is False
    assert report["body"]["approver"] == "Cavin"
    assert "tour-identity" in report["note"]


def test_the_portal_hides_the_identity_when_the_vault_is_not_named(tmp_path):
    """A plan without a value of the vault needs no identity."""
    from portal_harness import run_portal

    try:
        output = run_portal(
            tmp_path,
            """
        globalThis.responses["/api/plans"] = {
          body: {
            id: "plan1",
            request: {
              target: "cloud",
              service_name: "tour",
              namespace: "apps-tour",
            },
            stack: {
              language: "node",
              startup_values: [],
              evidence: [],
            },
            findings: [],
            key_vault_references: [],
          },
        };
        await globalThis.elements["plan-form"].listeners.submit[0]({
          preventDefault: function () {},
        });
        console.log(JSON.stringify({
          hidden: globalThis.elements["identity-box"].hidden,
        }));
        """,
        )
    except RuntimeError:
        pytest.skip("node is not installed")

    report = json.loads(output)
    assert report["hidden"] is True
