"""Tests for the checks on the generated artifacts."""

from __future__ import annotations

from deploy_agent.generators import render_manifests
from deploy_agent.models import DeploymentRequest, RepositoryRef, StackSpec
from deploy_agent.validation import check_dockerfile


def _request() -> DeploymentRequest:
    return DeploymentRequest(
        repository=RepositoryRef(provider="local", url="/tmp/app"),
        service_name="hello-world",
        namespace="apps",
        image_repository="helloworld",
    )


def test_a_sound_container_file_passes():
    text = """FROM node:20-alpine AS build
WORKDIR /src
COPY package.json ./
RUN npm install
COPY . .
FROM node:20-alpine AS runtime
ENV PORT=3000
RUN npm prune --omit=dev
EXPOSE 3000
CMD ["sh", "-c", "npm start"]
"""

    assert check_dockerfile(text) == []


def test_a_joined_command_is_caught():
    text = """FROM node:20-alpine
RUN npmprune --omit=dev
"""

    findings = check_dockerfile(text)

    assert findings
    assert "npmprune" in findings[0]


def test_an_unknown_instruction_is_caught():
    text = """FROM node:20-alpine
RUNN npm install
"""

    findings = check_dockerfile(text)

    assert findings
    assert "unknown instruction" in findings[0]


def test_an_environment_assignment_in_front_of_a_command_is_allowed():
    text = """FROM golang:1.22
RUN CGO_ENABLED=0 GOOS=linux go build -o /app/server ./...
"""

    assert check_dockerfile(text) == []


def test_the_gradle_wrapper_is_allowed():
    text = """FROM gradle:8.7-jdk17
RUN ./gradlew build -x test
"""

    assert check_dockerfile(text) == []


def test_an_empty_command_is_caught():
    text = """FROM node:20-alpine
RUN
"""

    findings = check_dockerfile(text)

    assert findings
    assert "empty command" in findings[0]


def test_the_manifests_carry_no_yaml_anchors():
    manifests = render_manifests(
        _request(), StackSpec(language="node", port=3000), "helloworld", "20260101-abcdef"
    )

    for name, content in manifests.items():
        assert "&id" not in content, name
        assert "*id" not in content, name
    assert "app: hello-world" in manifests["k8s/deployment.yaml"]
    assert "app: hello-world" in manifests["k8s/service.yaml"]
