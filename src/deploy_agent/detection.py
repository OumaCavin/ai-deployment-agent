"""Stack detection from a repository file tree.

Detection is deterministic and evidence based: every decision records the file
that justified it, so a reviewer can audit a plan without reading the code.
"""

from __future__ import annotations

import json
import re
from typing import Mapping, Sequence

from .models import StackSpec

_PORT_PATTERNS = (
    re.compile(r"process\.env\.PORT\s*\|\|\s*(\d{2,5})"),
    re.compile(r"(?i)\bport\b\s*:?=\s*(\d{2,5})"),
    re.compile(r"listen\(\s*(\d{2,5})"),
    re.compile(r"(?i)\.port\s*=\s*(\d{2,5})"),
    re.compile(r"(?i)server\.port\s*[=:]\s*(\d{2,5})"),
)

_DEFAULT_PORTS = {
    "dotnet": 8080,
    "node": 3000,
    "python": 8000,
    "java": 8080,
    "go": 8080,
}

# The lock file of each node package manager decides whether the install step
# may pin the exact dependency versions or has to resolve them.
_NODE_LOCKFILES = {
    "npm": "package-lock.json",
    "yarn": "yarn.lock",
    "pnpm": "pnpm-lock.yaml",
}

_NODE_BUILD_COMMANDS = {
    "npm": "npm run build",
    "yarn": "yarn build",
    "pnpm": "pnpm build",
}


def _node_install_command(package_manager: str, has_lockfile: bool) -> str:
    """Return the install command that matches the package manager.

    A reproducible install needs the lock file, so the command is only pinned
    when the repository actually carries one.
    """
    if package_manager == "npm":
        return "npm ci" if has_lockfile else "npm install"
    if package_manager == "yarn":
        return "yarn install --frozen-lockfile" if has_lockfile else "yarn install"
    return "pnpm install --frozen-lockfile" if has_lockfile else "pnpm install"


def detect_port(contents: Mapping[str, str]) -> int | None:
    """Infer the listening port from source files, when it is explicit."""
    for name, text in contents.items():
        if not text or len(text) > 400_000:
            continue
        if not name.endswith((".js", ".ts", ".py", ".go", ".java", ".cs", ".properties", ".yml", ".yaml")):
            continue
        for pattern in _PORT_PATTERNS:
            match = pattern.search(text)
            if match:
                port = int(match.group(1))
                if 1 < port < 65536:
                    return port
    return None


def detect_stack(files: Sequence[str], contents: Mapping[str, str] | None = None) -> StackSpec:
    """Detect the application stack from a repository file listing.

    The detector never executes repository content and never treats a file as
    an instruction source; file names and well-known manifest keys are the only
    inputs that influence the outcome.
    """
    contents = contents or {}
    names = [path.lower() for path in files]
    joined = "\n".join(names)

    if any(name.endswith(".csproj") or name.endswith(".fsproj") for name in names):
        evidence = [name for name in names if name.endswith((".csproj", ".fsproj"))][:3] or ["*.csproj"]
        return StackSpec(
            language="dotnet",
            framework=_dotnet_framework(names),
            runtime_version=_dotnet_version(contents),
            package_manager="nuget",
            port=detect_port(contents) or _DEFAULT_PORTS["dotnet"],
            build_command="dotnet publish -c Release -o /app",
            start_command="dotnet /app/app.dll",
            base_image="mcr.microsoft.com/dotnet/sdk:8.0",
            evidence=evidence,
            confidence="high",
            build_stage_command="dotnet publish -c Release -o /app",
        )

    if "package.json" in names:
        package = _read_json(contents, "package.json")
        dependencies = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
        framework = "node"
        if "next" in dependencies:
            framework = "nextjs"
        elif "nuxt" in dependencies:
            framework = "nuxt"
        elif "express" in dependencies:
            framework = "express"
        elif "@nestjs/core" in dependencies:
            framework = "nestjs"
        elif "vite" in dependencies:
            framework = "vite"
        package_manager = (
            "pnpm" if "pnpm-lock.yaml" in names else "yarn" if "yarn.lock" in names else "npm"
        )
        evidence = ["package.json"]
        lockfile = _NODE_LOCKFILES[package_manager]
        has_lockfile = lockfile in names
        if has_lockfile:
            evidence.append(lockfile)
        manifest_files = ["package.json"] + ([lockfile] if has_lockfile else [])
        install_command = _node_install_command(package_manager, has_lockfile)
        has_build_script = "build" in package.get("scripts", {})
        build_stage_command = _NODE_BUILD_COMMANDS[package_manager] if has_build_script else ""
        return StackSpec(
            language="node",
            runtime_version=str(package.get("engines", {}).get("node", "")) or "20",
            framework=framework,
            package_manager=package_manager,
            port=detect_port(contents) or _DEFAULT_PORTS["node"],
            build_command=(
                f"{install_command} && {build_stage_command}"
                if has_build_script
                else f"{install_command} --omit=dev"
            ),
            start_command="npm start" if package.get("scripts", {}).get("start") else "node server.js",
            base_image="node:20-alpine",
            evidence=evidence,
            confidence="high",
            install_command=install_command,
            build_stage_command=build_stage_command,
            manifest_files=manifest_files,
        )

    if "pyproject.toml" in names or "requirements.txt" in names or "setup.py" in names:
        haystack = _read_text(contents, "requirements.txt").lower() + _read_text(
            contents, "pyproject.toml"
        ).lower()
        framework = "python"
        if "fastapi" in haystack:
            framework = "fastapi"
        elif "flask" in haystack:
            framework = "flask"
        elif "django" in haystack:
            framework = "django"
        marker = "pyproject.toml" if "pyproject.toml" in names else "requirements.txt"
        install_command = (
            "pip install --no-cache-dir ."
            if marker == "pyproject.toml"
            else "pip install --no-cache-dir -r requirements.txt"
        )
        return StackSpec(
            language="python",
            framework=framework,
            runtime_version="3.11",
            package_manager="pip",
            port=detect_port(contents) or _DEFAULT_PORTS["python"],
            build_command=install_command,
            start_command=(
                "python -m uvicorn app:app --host 0.0.0.0 --port $PORT"
                if framework == "fastapi"
                else "python app.py"
            ),
            base_image="python:3.11-slim",
            evidence=[marker],
            confidence="high",
            install_command=install_command,
            manifest_files=[marker],
        )

    if "pom.xml" in names:
        return StackSpec(
            language="java",
            framework="maven",
            runtime_version="17",
            package_manager="maven",
            port=detect_port(contents) or _DEFAULT_PORTS["java"],
            build_command="mvn -B package -DskipTests",
            start_command="java -jar target/app.jar",
            base_image="eclipse-temurin:17-jdk",
            evidence=["pom.xml"],
            confidence="high",
            install_command="mvn -B dependency:go-offline",
            build_stage_command="mvn -B package -DskipTests",
            manifest_files=["pom.xml"],
        )

    if "build.gradle" in names or "build.gradle.kts" in names:
        return StackSpec(
            language="java",
            framework="gradle",
            runtime_version="17",
            package_manager="gradle",
            port=detect_port(contents) or _DEFAULT_PORTS["java"],
            build_command="./gradlew build -x test",
            start_command="java -jar build/libs/app.jar",
            base_image="eclipse-temurin:17-jdk",
            evidence=["build.gradle"],
            confidence="high",
            build_stage_command="./gradlew build -x test",
        )

    if "go.mod" in names:
        return StackSpec(
            language="go",
            framework="go",
            runtime_version="1.22",
            package_manager="go",
            port=detect_port(contents) or _DEFAULT_PORTS["go"],
            build_command="go build -o /app/server ./...",
            start_command="/app/server",
            base_image="golang:1.22",
            evidence=["go.mod"],
            confidence="high",
            install_command="go mod download",
            build_stage_command="CGO_ENABLED=0 GOOS=linux go build -o /app/server ./...",
            manifest_files=["go.mod"] + (["go.sum"] if "go.sum" in names else []),
        )

    return StackSpec(
        language="unknown",
        framework="unknown",
        port=detect_port(contents) or 8080,
        evidence=[joined[:200]] if joined else ["empty tree"],
        confidence="low",
    )


def _dotnet_framework(names: Sequence[str]) -> str:
    for name in names:
        if name.endswith(".csproj"):
            lowered = name.lower()
            if "webapi" in lowered or "web.api" in lowered:
                return "aspnet-webapi"
            if "web" in lowered:
                return "aspnet-mvc"
            return "dotnet"
    return "dotnet"


def _dotnet_version(contents: Mapping[str, str]) -> str:
    for name, text in contents.items():
        if name.lower().endswith((".csproj", ".fsproj")) and "targetframework" in text.lower():
            match = re.search(r"TargetFramework>net([0-9.]+)<", text)
            if match:
                return match.group(1)
    return "8.0"


def _read_text(contents: Mapping[str, str], name: str) -> str:
    for key, value in contents.items():
        if key.lower() == name.lower():
            return value
    return ""


def _read_json(contents: Mapping[str, str], name: str) -> dict:
    raw = _read_text(contents, name)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}
