"""Tests for the configuration loader."""

from __future__ import annotations

from deploy_agent.config import DEFAULT_BITBUCKET_WORKSPACE, Settings


def test_the_environment_variable_names_the_target_environment():
    settings = Settings.from_env({"ENVIRONMENT": "Development"})

    assert settings.target_environment == "Development"


def test_the_target_environment_has_a_default():
    settings = Settings.from_env({})

    assert settings.target_environment == "dev"


def test_the_portal_token_is_read_from_the_environment():
    settings = Settings.from_env({"DEPLOY_AGENT_PORTAL_TOKEN": "s3cret-value"})

    assert settings.portal_token == "s3cret-value"


def test_a_token_alone_configures_the_bitbucket_client():
    settings = Settings.from_env({"BITBUCKET_APP_PASSWORD": "secret-token"})

    assert settings.bitbucket is not None
    assert settings.bitbucket.app_password == "secret-token"
    assert settings.bitbucket.workspace == DEFAULT_BITBUCKET_WORKSPACE
    assert settings.bitbucket.auth_style == "bearer"


def test_without_any_bitbucket_signal_there_is_no_client():
    settings = Settings.from_env({})

    assert settings.bitbucket is None


def test_the_repository_slug_is_optional():
    settings = Settings.from_env({"BITBUCKET_APP_PASSWORD": "secret-token"})

    assert settings.bitbucket is not None
    assert settings.bitbucket.repository == ""


def test_the_workspace_and_auth_style_are_read():
    settings = Settings.from_env(
        {
            "BITBUCKET_APP_PASSWORD": "secret-token",
            "BITBUCKET_WORKSPACE": "other-workspace",
            "BITBUCKET_AUTH": "basic",
        }
    )

    assert settings.bitbucket is not None
    assert settings.bitbucket.workspace == "other-workspace"
    assert settings.bitbucket.auth_style == "basic"


def test_azure_devops_needs_all_three_values():
    assert Settings.from_env({"AZURE_DEVOPS_ORG": "org"}).azure_devops is None

    settings = Settings.from_env(
        {
            "AZURE_DEVOPS_ORG": "org",
            "AZURE_DEVOPS_PROJECT": "project",
            "AZURE_DEVOPS_PAT": "pat",
        }
    )

    assert settings.azure_devops is not None
