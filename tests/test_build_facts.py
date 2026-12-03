"""Tests for the build facts the detector records.

A repository without a lock file or without a build script must still produce
a container file that builds, because the sample application has neither.
"""

from __future__ import annotations

from deploy_agent.detection import detect_stack
from deploy_agent.generators import render_dockerfile

PACKAGE_JSON = """{
  "name": "hello-world",
  "version": "1.0.0",
  "scripts": {"start": "node server.js"},
  "dependencies": {"express": "^4.18.0"}
}"""

PACKAGE_JSON_WITH_BUILD = """{
  "name": "hello-world",
  "version": "1.0.0",
  "scripts": {"start": "node server.js", "build": "tsc"},
  "dependencies": {"express": "^4.18.0"}
}"""


def _node(files, package=PACKAGE_JSON):
    return detect_stack(files, {"package.json": package})


def test_a_repository_without_a_lock_file_resolves_its_dependencies():
    stack = _node(["package.json"])

    assert stack.install_command == "npm install"
    assert stack.manifest_files == ["package.json"]
    assert stack.build_command == "npm install --omit=dev"


def test_a_repository_with_a_lock_file_pins_its_dependencies():
    stack = _node(["package.json", "package-lock.json"])

    assert stack.install_command == "npm ci"
    assert stack.manifest_files == ["package.json", "package-lock.json"]
    assert "package-lock.json" in stack.evidence


def test_the_build_step_is_only_rendered_when_the_project_defines_one():
    without = _node(["package.json"])
    with_build = _node(["package.json"], PACKAGE_JSON_WITH_BUILD)

    assert without.build_stage_command == ""
    assert with_build.build_stage_command == "npm run build"


def test_the_container_file_builds_a_repository_without_a_lock_file():
    stack = _node(["package.json"])

    dockerfile = render_dockerfile(stack)

    assert "COPY package.json ./" in dockerfile
    assert "npm ci" not in dockerfile
    assert "npm run build" not in dockerfile
    assert "RUN npm install" in dockerfile
    assert "npm prune --omit=dev" in dockerfile


def test_the_container_file_builds_a_repository_with_a_lock_file():
    stack = _node(["package.json", "package-lock.json"])

    dockerfile = render_dockerfile(stack)

    assert "COPY package.json package-lock.json ./" in dockerfile
    assert "RUN npm ci" in dockerfile


def test_the_container_file_runs_the_build_when_the_project_defines_one():
    stack = _node(["package.json"], PACKAGE_JSON_WITH_BUILD)

    dockerfile = render_dockerfile(stack)

    assert "RUN npm run build" in dockerfile


def test_the_python_container_file_installs_the_requirements():
    stack = detect_stack(["requirements.txt"], {"requirements.txt": "fastapi==0.110\n"})

    dockerfile = render_dockerfile(stack)

    assert "pip install --no-cache-dir -r requirements.txt" in dockerfile
    assert stack.install_command == "pip install --no-cache-dir -r requirements.txt"
