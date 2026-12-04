"""Tests for the conformance checks on the generated artifacts.

The templates are the guarantee that the deployment scripts, the security
settings and the pipeline steps follow the practices the platform holds to.
The checks report a deviation, so a reviewer sees it in the findings of the
plan instead of in a failed build.
"""

from __future__ import annotations

from deploy_agent.validation import (
    check_container_user,
    check_dockerfile,
    check_pipeline,
    check_secrets,
)


def _pipeline() -> str:
    return """trigger:
  branches:
    include:
      - main

stages:
- stage: Build
  jobs:
  - job: BuildImage
    steps:
    - checkout: self
      persistCredentials: false
    - task: Docker@2
      inputs:
        command: login
    - task: Docker@2
      inputs:
        command: buildAndPush
- stage: Deploy
  dependsOn: Build
  jobs:
  - job: DeployManifests
    steps:
    - task: KubernetesManifest@1
      inputs:
        action: deploy
"""


def test_a_generated_pipeline_follows_the_practices():
    assert check_pipeline(_pipeline()) == []


def test_a_pipeline_without_the_registry_login_is_reported():
    pipeline = _pipeline().replace("command: login", "command: noop")

    findings = check_pipeline(pipeline)

    assert any("log in" in finding for finding in findings)


def test_a_pipeline_that_keeps_the_credentials_is_reported():
    pipeline = _pipeline().replace("persistCredentials: false", "persistCredentials: true")

    findings = check_pipeline(pipeline)

    assert any("keeps the credentials" in finding for finding in findings)


def test_a_pipeline_that_applies_before_it_builds_is_reported():
    pipeline = _pipeline().replace("dependsOn: Build", "dependsOn: none")

    findings = check_pipeline(pipeline)

    assert any("wait for the build" in finding for finding in findings)


def test_a_pipeline_without_the_tasks_is_reported():
    findings = check_pipeline("trigger: []\n")

    assert any("Docker task" in finding for finding in findings)
    assert any("Kubernetes task" in finding for finding in findings)


def test_a_container_that_runs_as_root_is_reported():
    assert check_container_user("FROM node:20-alpine\nUSER root\n") == [
        "the container runs as root"
    ]


def test_a_container_without_an_account_is_reported():
    findings = check_container_user("FROM node:20-alpine\nCMD [\"node\"]\n")

    assert findings == [
        "the container file does not name the account the container runs as"
    ]


def test_a_container_that_names_an_account_is_accepted():
    assert check_container_user("FROM node:20-alpine\nUSER node\n") == []


def test_a_credential_in_a_generated_file_is_reported():
    files = {"k8s/deployment.yaml": "  authorization: Bearer abcdefghijklmnop\n"}

    findings = check_secrets(files)

    assert any("bearer token" in finding for finding in findings)


def test_a_password_in_a_generated_file_is_reported():
    files = {"Dockerfile": "ENV APP_PASSWORD=verysecretvalue\n"}

    findings = check_secrets(files)

    assert any("password" in finding for finding in findings)


def test_a_file_without_a_credential_is_accepted():
    files = {
        "Dockerfile": "FROM node:20-alpine\nUSER node\n",
        "azure-pipelines.yaml": "variables:\n  imageTag: '20240101'\n",
    }

    assert check_secrets(files) == []


def test_the_account_of_a_container_is_checked_with_the_rest():
    findings = check_dockerfile("FROM node:20-alpine\nRUN npm install\n")

    assert findings == []
