"""Tests for the handling of example values.

A configuration that was copied from the example file is not a configuration,
so an example value must never reach a cluster or a registry.
"""

from __future__ import annotations

from deploy_agent.config import Settings, read_value


def test_an_example_value_is_read_as_absent():
    assert read_value({"KUBECONFIG_CONTEXT": "your-context"}, "KUBECONFIG_CONTEXT") == ""
    assert read_value({"AZURE_DEVOPS_ORG": "your-organization"}, "AZURE_DEVOPS_ORG") == ""
    assert read_value({"KUBECONFIG": "/path/to/kubeconfig"}, "KUBECONFIG") == ""


def test_a_real_value_is_kept():
    assert read_value({"KUBECONFIG_CONTEXT": "kind-deploy-agent"}, "KUBECONFIG_CONTEXT") == (
        "kind-deploy-agent"
    )
    assert read_value({"AZURE_DEVOPS_ORG": "my-org"}, "AZURE_DEVOPS_ORG") == "my-org"


def test_the_example_context_does_not_reach_the_settings():
    settings = Settings.from_env({"KUBECONFIG_CONTEXT": "your-context"})

    assert settings.kubernetes.context == ""


def test_the_example_token_is_not_a_credential():
    settings = Settings.from_env({"BITBUCKET_APP_PASSWORD": "your-api-token"})

    assert settings.bitbucket is None


def test_the_example_organization_is_not_a_connection():
    settings = Settings.from_env(
        {
            "AZURE_DEVOPS_ORG": "your-organization",
            "AZURE_DEVOPS_PROJECT": "your-project",
            "AZURE_DEVOPS_PAT": "your-personal-access-token",
        }
    )

    assert settings.azure_devops is None


def test_a_real_credential_still_configures_the_client():
    settings = Settings.from_env({"BITBUCKET_APP_PASSWORD": "ATATT-real-token"})

    assert settings.bitbucket is not None
    assert settings.bitbucket.app_password == "ATATT-real-token"
