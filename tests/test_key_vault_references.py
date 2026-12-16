"""Tests for the values that live in Azure Key Vault.

A reference names the value the application reads and the place of it in
the vault. The value itself never reaches the agent: the Key Vault CSI
driver syncs it into the namespace of the cloud path.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from deploy_agent.config import Settings
from deploy_agent.deployments import DeploymentLedger
from deploy_agent.errors import ConfigurationError
from deploy_agent.models import (
    DeploymentJob,
    DeploymentRequest,
    KeyVaultReference,
    RepositoryRef,
)
from deploy_agent.orchestrator import DeploymentAgent
from deploy_agent.security import AuditLog

from conftest import FakeKubernetes


def _agent(tmp_path, kube=None) -> DeploymentAgent:
    settings = Settings.from_env()
    return DeploymentAgent(
        settings,
        kube=kube or FakeKubernetes(),
        audit=AuditLog(path=tmp_path / "audit" / "agent.log"),
        ledger=DeploymentLedger(str(tmp_path / "state" / "deployments.jsonl")),
    )


@pytest.fixture()
def tour_app(tmp_path: Path) -> Path:
    """An application that reads two values before it serves."""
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
        "const supabase = process.env.SUPABASE_URL;\n"
        "const stripe = process.env.STRIPE_SECRET_KEY;\n"
        "app.listen(process.env.PORT || 3000);\n",
        encoding="utf-8",
    )
    return root


def _reference(name: str = "STRIPE_SECRET_KEY") -> KeyVaultReference:
    return KeyVaultReference(
        name=name,
        vault_uri="https://tour-vault.vault.azure.net",
        secret_name="stripe-secret",
        version="abc123",
        client_id="11111111-2222-3333-4444-555555555555",
        tenant_id="99999999-8888-7777-6666-555555555555",
    )


def _request(folder: Path, target: str = "cloud") -> DeploymentRequest:
    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url=str(folder), branch="main"),
        service_name="tour",
        namespace="apps-tour",
        target=target,
        key_vault_references=[_reference()],
    )


def test_the_manifest_carries_the_reference_and_no_value(tmp_path, tour_app):
    """The driver syncs the value, and the agent never holds it."""
    agent = _agent(tmp_path)

    plan = agent.plan(_request(tour_app))

    document = yaml.safe_load(plan.artifacts.manifests["k8s/key-vault.yaml"])
    assert document["kind"] == "SecretProviderClass"
    assert document["spec"]["provider"] == "azure"
    assert document["spec"]["parameters"]["vaultName"] == "tour-vault.vault.azure.net"
    assert document["spec"]["parameters"]["objectName"] == "stripe-secret"
    assert document["spec"]["parameters"]["objectVersion"] == "abc123"
    secret = document["spec"]["secretObjects"][0]
    assert secret["objectAlias"] == "STRIPE_SECRET_KEY"
    assert secret["secretName"] == "tour-vault-stripe-secret-key"
    # The value itself is nowhere in the artifacts.
    for name, content in plan.artifacts.as_file_map().items():
        assert "sk_live" not in content, name


def test_the_workload_reads_the_value_from_the_synced_secret(tmp_path, tour_app):
    """The pod names the secret the driver syncs into."""
    agent = _agent(tmp_path)

    plan = agent.plan(_request(tour_app))

    deployment = yaml.safe_load(plan.artifacts.manifests["k8s/deployment.yaml"])
    environment = deployment["spec"]["template"]["spec"]["containers"][0]["env"]
    sources = {
        entry["name"]: entry["valueFrom"]["secretKeyRef"]["name"]
        for entry in environment
        if "valueFrom" in entry
    }
    assert sources["STRIPE_SECRET_KEY"] == "tour-vault-stripe-secret-key"
    assert sources["SUPABASE_URL"] == "tour-values"
    annotations = deployment["spec"]["template"]["metadata"]["annotations"]
    assert annotations["azure.workload.identity/use"] == "true"
    assert annotations["azure.workload.identity/client-id"] == (
        "11111111-2222-3333-4444-555555555555"
    )


def test_the_local_path_refuses_a_reference(tmp_path, tour_app):
    """The local cluster carries no driver, so the reference is refused."""
    agent = _agent(tmp_path)

    with pytest.raises(ConfigurationError) as failure:
        agent.plan(_request(tour_app, target="local"))

    assert "cloud path" in str(failure.value)
    assert failure.value.hint


def test_the_values_of_the_vault_are_not_the_values_of_the_operator(tmp_path, tour_app):
    """The secret of the operator holds the values that are not in the vault."""
    agent = _agent(tmp_path)
    plan = agent.plan(_request(tour_app))
    agent.register_plan(plan)

    result = agent.apply_secret(
        plan,
        {"SUPABASE_URL": "https://example.test", "STRIPE_SECRET_KEY": "ignored"},
        "cavin.otieno",
    )

    assert "STRIPE_SECRET_KEY" not in result["keys"]
    assert "SUPABASE_URL" in result["keys"]


def test_the_plan_names_the_values_that_come_from_the_vault(tmp_path, tour_app):
    """The plan says which values the driver syncs."""
    agent = _agent(tmp_path)

    plan = agent.plan(_request(tour_app))

    assert plan.key_vault_references[0].name == "STRIPE_SECRET_KEY"
    assert any(
        "Azure Key Vault" in finding for finding in plan.findings
    )


def test_the_portal_does_not_ask_for_the_values_of_the_vault(tmp_path, tour_app):
    """The panel of the values names the values the cluster syncs."""
    agent = _agent(tmp_path)
    client = TestClient(create_app(Settings.from_env(), agent))

    plan = client.post(
        "/api/plans",
        json={
            "repository": {
                "provider": "local",
                "url": str(tour_app),
                "branch": "main",
            },
            "service_name": "tour",
            "namespace": "apps-tour",
            "target": "cloud",
            "key_vault_references": [
                {
                    "name": "STRIPE_SECRET_KEY",
                    "vault_uri": "https://tour-vault.vault.azure.net",
                    "secret_name": "stripe-secret",
                    "version": "abc123",
                }
            ],
        },
    ).json()

    answer = client.get(f"/api/plans/{plan['id']}/secret").json()

    assert answer["referenced"] == ["STRIPE_SECRET_KEY"]
    assert "STRIPE_SECRET_KEY" not in answer["required"]


def test_the_command_line_reads_a_reference(monkeypatch, tmp_path, capsys):
    """The reference names the place of the value, and never the value."""
    from deploy_agent.cli import main

    app = tmp_path / "tour"
    app.mkdir()
    (app / "package.json").write_text(
        json.dumps({"name": "tour", "dependencies": {"express": "^4.18.0"}}),
        encoding="utf-8",
    )
    plan_path = tmp_path / "plan.json"

    main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--service",
            "tour",
            "--target",
            "cloud",
            "--keyvault-reference",
            "STRIPE_SECRET_KEY=tour-vault.vault.azure.net/stripe-secret/abc123",
            "--output",
            str(plan_path),
        ]
    )

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    reference = plan["key_vault_references"][0]
    assert reference["name"] == "STRIPE_SECRET_KEY"
    assert reference["vault_uri"] == "https://tour-vault.vault.azure.net"
    assert reference["secret_name"] == "stripe-secret"
    assert reference["version"] == "abc123"


def test_a_reference_without_a_secret_is_refused(monkeypatch, tmp_path, capsys):
    """A reference that names no secret names no value for the reader."""
    from deploy_agent.cli import main

    app = tmp_path / "tour"
    app.mkdir()
    (app / "package.json").write_text(
        json.dumps({"name": "tour", "dependencies": {"express": "^4.18.0"}}),
        encoding="utf-8",
    )

    exit_code = main(
        [
            "plan",
            "--repo",
            str(app),
            "--provider",
            "local",
            "--service",
            "tour",
            "--target",
            "cloud",
            "--keyvault-reference",
            "STRIPE_SECRET_KEY=tour-vault.vault.azure.net",
        ]
    )

    assert exit_code == 2
    error = capsys.readouterr().err
    assert "needs the address of the vault" in error


def test_the_form_sends_the_references_of_the_vault(tmp_path):
    """The references of the form travel with the plan."""
    from portal_harness import run_portal

    try:
        output = run_portal(
            tmp_path,
            """
        await globalThis.elements["key-vault-add-button"].listeners.click[0]();
        const row = globalThis.elements["key-vault-references"].children[0];
        row.querySelector(".vault-name").value = "STRIPE_SECRET_KEY";
        row.querySelector(".vault-vault").value =
          "https://tour-vault.vault.azure.net";
        row.querySelector(".vault-secret").value = "stripe-secret";
        row.querySelector(".vault-version").value = "abc123";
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
                version: "abc123",
              },
            ],
          },
        };
        await globalThis.elements["plan-form"].listeners.submit[0]({
          preventDefault: function () {},
        });
        const calls = globalThis.calls.filter(function (call) {
          return call.url === "/api/plans";
        });
        console.log(JSON.stringify({
          body: calls[0].body,
          plan: globalThis.elements["plan-output"].textContent,
        }));
        """,
        )
    except RuntimeError:
        pytest.skip("node is not installed")

    report = json.loads(output)
    references = report["body"]["key_vault_references"]
    assert len(references) == 1
    assert references[0]["name"] == "STRIPE_SECRET_KEY"
    assert references[0]["vault_uri"] == "https://tour-vault.vault.azure.net"
    assert references[0]["secret_name"] == "stripe-secret"
    assert references[0]["version"] == "abc123"
    assert "1 vault reference" in report["plan"]


def test_the_plan_says_that_the_cluster_carries_the_driver(tmp_path, tour_app):
    """The driver is not the agent's to install, so the plan checks it."""
    agent = _agent(tmp_path)

    plan = agent.plan(_request(tour_app))

    assert any(
        "the cluster carries the Key Vault CSI driver" in finding
        for finding in plan.findings
    )


def test_the_plan_says_that_the_driver_is_missing(tmp_path, tour_app):
    """A cluster without the driver never syncs the values of the vault."""
    cluster = FakeKubernetes()
    cluster.probe = lambda args, context="", namespace=None: (1, "not found")
    agent = _agent(tmp_path, cluster)

    plan = agent.plan(_request(tour_app))

    assert any(
        "the cluster carries no SecretProviderClass" in finding
        for finding in plan.findings
    )


def test_the_observation_names_the_value_the_driver_did_not_sync(tmp_path, tour_app):
    """A value the vault never delivered is named by the observation."""
    agent = _agent(tmp_path)
    plan = agent.plan(_request(tour_app))
    agent.register_plan(plan)
    cluster = FakeKubernetes(secret_keys={"tour-values": ["SUPABASE_URL"]})
    agent = _agent(tmp_path, cluster)
    agent.register_plan(plan)
    job = DeploymentJob(id="job1", plan_id=plan.id, status="deployed")

    result = agent.observe(job)

    signatures = [finding.signature for finding in result.findings]
    assert "vault_value_missing" in signatures
    finding = next(
        item for item in result.findings if item.signature == "vault_value_missing"
    )
    assert "STRIPE_SECRET_KEY" in finding.summary
    assert "stripe-secret" in finding.summary


def test_the_observation_names_the_value_the_secret_does_not_carry(tmp_path, tour_app):
    """A value of the operator that the secret does not carry is named."""
    agent = _agent(tmp_path)
    plan = agent.plan(_request(tour_app))
    agent.register_plan(plan)
    cluster = FakeKubernetes(secret_keys={"tour-values": []})
    agent = _agent(tmp_path, cluster)
    agent.register_plan(plan)
    job = DeploymentJob(id="job1", plan_id=plan.id, status="deployed")

    result = agent.observe(job)

    findings = [
        item for item in result.findings if item.signature == "missing_secret_value"
    ]
    assert findings, "the value the secret does not carry was not named"
    assert "SUPABASE_URL" in findings[0].summary
