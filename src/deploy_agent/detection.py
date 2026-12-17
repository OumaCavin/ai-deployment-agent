"""Stack detection from a repository file tree.

Detection is deterministic and evidence based: every decision records the file
that justified it, so a reviewer can audit a plan without reading the code.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Mapping, Sequence

from .models import StackSpec

_PORT_PATTERNS = (
    re.compile(r"process\.env\.PORT\s*\|\|\s*(\d{2,5})"),
    re.compile(r"(?i)\bport\b\s*:?=\s*(\d{2,5})"),
    re.compile(r"listen\(\s*(\d{2,5})"),
    re.compile(r"(?i)\.port\s*=\s*(\d{2,5})"),
    re.compile(r"(?i)server\.port\s*[=:]\s*(\d{2,5})"),
)

# The readiness probe has to point at a path that answers, so the path is
# read from the source instead of guessed.
_HEALTH_ROUTE = re.compile(
    r"(?:\.\s*(?:mapget|map|get|route|handlefunc|handle)\s*\(|\bHandleFunc\s*\()"
    r"\s*[\x27\x22](/[^\x27\x22\s]*)[\x27\x22]",
    re.IGNORECASE,
)

# A path qualifies when one of its segments names the route, so a path
# such as "/delivery" is not mistaken for a liveness route.
_HEALTH_SEGMENTS = frozenset(
    {
        "health",
        "healthz",
        "healthy",
        "live",
        "liveness",
        "ping",
        "ready",
        "readiness",
        "status",
    }
)

# The modules a node program may require without declaring them.
_NODE_BUILTINS = frozenset(
    {
        "assert",
        "buffer",
        "child_process",
        "cluster",
        "console",
        "crypto",
        "dns",
        "events",
        "fs",
        "http",
        "https",
        "module",
        "net",
        "os",
        "path",
        "process",
        "punycode",
        "querystring",
        "readline",
        "stream",
        "string_decoder",
        "timers",
        "tls",
        "url",
        "util",
        "v8",
        "vm",
        "worker_threads",
        "zlib",
    }
)

_REQUIRE = re.compile(r"""require\s*\(\s*['"]([^'"]+)['"]""")

_SOURCE_SUFFIXES = (".js", ".cjs", ".mjs", ".ts", ".tsx", ".jsx")

# A route may live in any language the agent detects.
_ROUTE_SUFFIXES = (
    ".cs",
    ".go",
    ".java",
    ".js",
    ".cjs",
    ".mjs",
    ".php",
    ".py",
    ".rb",
    ".ts",
    ".tsx",
    ".jsx",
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

# The files that hold the entry point of a node application, in the order
# they are looked for. The detector only names a file the repository
# actually carries, so the image never starts a file that is not there.
_NODE_ENTRY_FILES = (
    "server.js",
    "index.js",
    "app.js",
    "main.js",
    "src/server.js",
    "src/index.js",
    "src/app.js",
    "src/main.js",
)

# The files that hold the entry point of a python application.
_PYTHON_ENTRY_FILES = (
    "app.py",
    "main.py",
    "server.py",
    "run.py",
    "wsgi.py",
    "src/app.py",
    "src/main.py",
)


# The manifests that mark the directory of an application. A repository
# that holds its application in a folder of its own is a monorepo, and a
# detector that only reads the root of the repository finds nothing in it.
_APP_MANIFESTS = (
    "package.json",
    "pipfile",
    "poetry.lock",
    "pyproject.toml",
    "requirements.txt",
    "setup.py",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "go.mod",
)

# The frameworks that answer a request. A manifest that declares one of
# them holds an application and not a library.
_SERVER_FRAMEWORKS = (
    "express",
    "fastify",
    "koa",
    "hapi",
    "echo",
    "fiber",
    "gin",
    "gin-gonic",
    "@nestjs/core",
    "next",
    "nuxt",
    "fastapi",
    "flask",
    "django",
)

# The call that binds a port. The application that binds one is a
# service, and a service is what a deployment runs.
_LISTEN = re.compile(
    r"\.listen\s*\(|\.ListenAndServe\s*\(|uvicorn\.run\s*\(|createServer\s*\("
    r"|application\.run\s*\(|app\.run\s*\("
)

# The files that hold the entry point of a service, whatever its language.
_ENTRY_NAMES = (
    "app.py",
    "main.py",
    "server.py",
    "main.go",
    "program.cs",
    "app.js",
    "index.js",
    "main.js",
    "server.js",
)

# The code of a program, in the languages the detector reads.
_CODE_SUFFIXES = (
    ".cjs",
    ".cs",
    ".go",
    ".java",
    ".js",
    ".jsx",
    ".kt",
    ".mjs",
    ".py",
    ".ts",
    ".tsx",
)

# The values a program reads from its environment. Every stack the agent
# deploys reads its environment in its own way, and a value the detector
# cannot see is a value the operator has to name.
_ENV_READ = re.compile(
    r"process\.env\.([A-Za-z_][A-Za-z0-9_]*)"
    r"|process\.env\[\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s*\]"
    r"|os\.environ\.get\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]"
    r"|os\.environ\[\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s*\]"
    r"|os\.getenv\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]"
    r"|System\.getenv\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]"
    r"|os\.Getenv\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]"
    r"|Environment\.GetEnvironmentVariable\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]"
)

# The name of a module a package manager can install. The name comes
# from the source of the application, so it is checked before it ever
# reaches a command line.
PACKAGE_NAME = re.compile(r"^(@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*$")

# The values the agent supplies itself, so they never belong in a secret.
_AGENT_VALUES = frozenset({"PORT", "NODE_ENV"})

# The suffixes of the source of a stack. The detector prefers the stack
# of the first manifest it finds, so the source it reads is the source
# of that stack.
_STACK_SOURCE_SUFFIXES = {
    "dotnet": (".cs",),
    "node": (".cjs", ".js", ".jsx", ".mjs", ".ts", ".tsx"),
    "python": (".py",),
    "java": (".java", ".kt"),
    "go": (".go",),
}

# Every suffix, for a repository whose applications do not agree on a
# stack.
_ALL_SOURCE_SUFFIXES = tuple(
    suffix
    for suffixes in _STACK_SOURCE_SUFFIXES.values()
    for suffix in suffixes
)


def _language_of(names: Sequence[str]) -> str:
    """Return the stack the manifests of a folder point at."""
    if any(name.endswith((".csproj", ".fsproj")) for name in names):
        return "dotnet"
    if "package.json" in names:
        return "node"
    if any(name in {"requirements.txt", "pyproject.toml", "setup.py"} for name in names):
        return "python"
    if any(name in {"pom.xml", "build.gradle", "build.gradle.kts"} for name in names):
        return "java"
    if "go.mod" in names:
        return "go"
    return ""


def source_suffixes(
    files: Sequence[str], app_roots: Sequence[str] = ()
) -> tuple[str, ...]:
    """Return the suffixes of the source of the stack the repository holds.

    A repository may hold a helper of another language beside its
    application, and the values that helper reads are not values the
    application reads. Only the source of the stack the plan deploys is
    read, unless the applications of the repository do not agree on a
    stack, and then every source is read.
    """
    roots = sorted({root.lower() for root in app_roots}) or [""]
    languages: set[str] = set()
    for root in roots:
        prefix = f"{root}/" if root else ""
        names = []
        for path in files:
            lowered = path.lower()
            if prefix:
                if not lowered.startswith(prefix):
                    continue
            elif "/" in lowered:
                continue
            names.append(lowered.rsplit("/", 1)[-1])
        language = _language_of(names)
        if language:
            languages.add(language)
    if len(languages) == 1:
        return _STACK_SOURCE_SUFFIXES[languages.pop()]
    return _ALL_SOURCE_SUFFIXES

# The mount point of a rate limiter. A limiter in front of the health
# route counts the probes, and the probes come from the node, so every
# pod on the node shares one counter.
_LIMITER_MOUNT = re.compile(
    r"\.use\(\s*['\"]([^'\"]*)['\"]\s*,\s*([A-Za-z_$][A-Za-z0-9_$]*)"
)
_GLOBAL_LIMITER = re.compile(r"\.use\(\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*\)")

# How deep into a repository an application may live. A folder of a
# folder is still an application, a path of a path is a project of a
# project and the detector does not guess that far.
_MAX_APP_DEPTH = 2


def candidate_roots(files: Sequence[str]) -> list[str]:
    """Return the directories of a repository that hold an application.

    A repository that keeps its application in a folder of its own is a
    monorepo, and the folders are named here so the detector looks into
    them instead of reporting that the repository holds no runtime.
    """
    roots: set[str] = set()
    for path in files:
        lowered = path.lower()
        name = lowered.rsplit("/", 1)[-1]
        if name in _APP_MANIFESTS or name.endswith((".csproj", ".fsproj")):
            directory = lowered.rsplit("/", 1)[0] if "/" in lowered else ""
            if directory.count("/") <= _MAX_APP_DEPTH:
                roots.add(directory)
    return sorted(roots)


def scope_repository(
    files: Sequence[str], contents: Mapping[str, str], root: str
) -> tuple[list[str], dict[str, str]]:
    """Return the files and the contents of one application of a repository."""
    if not root:
        return list(files), dict(contents)
    prefix = f"{root}/"
    lowered = prefix.lower()

    def inside(path: str) -> bool:
        return path.lower().startswith(lowered)

    scoped_files = [path[len(prefix):] for path in files if inside(path)]
    scoped_contents = {
        key[len(prefix):]: value for key, value in contents.items() if inside(key)
    }
    return scoped_files, scoped_contents


def _serves_a_port(contents: Mapping[str, str]) -> bool:
    """Whether the code of an application binds a port."""
    for name, text in sorted(contents.items()):
        if not name.endswith(_CODE_SUFFIXES):
            continue
        if _LISTEN.search(text or ""):
            return True
    return False


def _root_score(root: str, files: Sequence[str], contents: Mapping[str, str]) -> int:
    """Return how much an application of a folder looks like a service."""
    scoped_files, scoped_contents = scope_repository(files, contents, root)
    score = 0
    package = _read_json(scoped_contents, "package.json")
    dependencies = {
        **package.get("dependencies", {}),
        **package.get("devDependencies", {}),
    }
    if any(name in dependencies for name in _SERVER_FRAMEWORKS):
        score += 2
    scripts = package.get("scripts") or {}
    if scripts.get("start"):
        score += 1
    if scripts.get("build"):
        score += 1
    if _serves_a_port(scoped_contents):
        score += 3
    names = {path.lower().rsplit("/", 1)[-1] for path in scoped_files}
    if names & set(_ENTRY_NAMES):
        score += 1
    return score


def detect_app_root(
    files: Sequence[str], contents: Mapping[str, str]
) -> tuple[str, list[str]]:
    """Return the directory that holds the application and the other ones.

    A repository that holds several applications deploys one of them, and
    the choice is made by the evidence: the application that serves a
    request is the one a deployment runs. The folders that were not
    chosen are returned with it, so the plan can name them.
    """
    candidates = candidate_roots(files)
    if not candidates:
        return "", []
    if "" in candidates:
        # A manifest at the root of the repository is the application of
        # the repository, and a folder beside it holds a part of it.
        return "", [root for root in candidates if root]
    ranked = sorted(
        candidates,
        key=lambda root: (
            -_root_score(root, files, contents),
            root.count("/"),
            root,
        ),
    )
    chosen = ranked[0]
    return chosen, [root for root in sorted(candidates) if root != chosen]


def detect_limiter_mount(contents: Mapping[str, str]) -> str | None:
    """Return the path a rate limiter is mounted on.

    The empty path of the answer is the root, which means a limiter in
    front of every route. None means that the source mounts no limiter.
    The mount is read from the source, because a limiter in front of the
    health route counts the probes of the cluster against its own budget.
    """
    for name, text in sorted(contents.items()):
        if not name.endswith(_CODE_SUFFIXES):
            continue
        body = text or ""
        for match in _LIMITER_MOUNT.finditer(body):
            if "limit" in match.group(2).lower():
                return match.group(1) or "/"
        for match in _GLOBAL_LIMITER.finditer(body):
            if "limit" in match.group(1).lower():
                return "/"
    return None


def detect_startup_values(contents: Mapping[str, str]) -> list[str]:
    """Return the values an application reads from its environment.

    A value the application reads before it serves belongs in a secret of
    the namespace, and the agent cannot invent a value, so the plan names
    it instead of writing one into an artifact.
    """
    values: set[str] = set()
    for name, text in sorted(contents.items()):
        if not name.endswith(_CODE_SUFFIXES):
            continue
        for match in _ENV_READ.finditer(text or ""):
            value = next((group for group in match.groups() if group), "")
            if value and value not in _AGENT_VALUES:
                values.add(value)
    return sorted(values)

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


def _entry_file(names: Sequence[str], candidates: Sequence[str]) -> str:
    """Return the first candidate the repository actually carries."""
    for candidate in candidates:
        if candidate in names:
            return candidate
    return ""


def _node_start_command(
    package: Mapping[str, object],
    package_manager: str,
    names: Sequence[str],
) -> str:
    """Return the command that starts a node application.

    The start script of the project is used when the project defines
    one. Otherwise the entry file the repository carries is named. A
    project without a start script and without an entry file has no
    start command, and the plan says so instead of naming a file that
    is not there.
    """
    scripts = package.get("scripts") or {}
    if isinstance(scripts, Mapping) and scripts.get("start"):
        return f"{package_manager} start"
    entry = _entry_file(names, _NODE_ENTRY_FILES)
    return f"node {entry}" if entry else ""


def _python_start_command(framework: str, names: Sequence[str]) -> str:
    """Return the command that starts a python application.

    The entry file the repository carries is named, so the image never
    starts a module that the project does not have.
    """
    if framework == "django":
        return "python manage.py runserver 0.0.0.0:$PORT" if "manage.py" in names else ""
    if framework == "fastapi":
        module = "app" if "app.py" in names else ("main" if "main.py" in names else "")
        if not module:
            return ""
        return f"python -m uvicorn {module}:app --host 0.0.0.0 --port $PORT"
    entry = _entry_file(names, _PYTHON_ENTRY_FILES)
    return f"python {entry}" if entry else ""


def _maven_artifact(contents: Mapping[str, str]) -> str:
    """Return the name of the jar a maven build produces.

    The artifact of the project itself is the one that is not inside the
    parent block, so the parent is removed before the name is read.
    """
    for name, text in contents.items():
        if not name.endswith("pom.xml") or not text:
            continue
        body = re.sub(r"<parent>.*?</parent>", "", text, flags=re.S)
        match = re.search(r"<artifactId>([^<]+)</artifactId>", body)
        if match:
            return match.group(1).strip()
    return ""


def _gradle_project_name(contents: Mapping[str, str]) -> str:
    """Return the name of the jar a gradle build produces."""
    for name, text in contents.items():
        if not name.endswith(("settings.gradle", "settings.gradle.kts")) or not text:
            continue
        match = re.search(r"rootProject\.name\s*=\s*['\"]([^'\"]+)['\"]", text)
        if match:
            return match.group(1).strip()
    return ""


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


# The call that binds the address of the application. A process that
# binds the loopback address is not reachable from the node, so the
# readiness probe of the cluster never gets an answer from it and the
# rollout cannot finish.
_LOOPBACK_BIND = re.compile(
    r"(?i)(?:\.listen|ListenAndServe|\.run|\.Run|UseUrls|run_simple)"
    r"\s*\([^\n)]{0,120}?(127\.0\.0\.1|localhost|::1)"
)


# The flag that carries the port of a server in a command. The start
# command of a project names the port it serves, and that port is the
# one the probe has to check.
_COMMAND_PORT_PATTERNS = (
    re.compile(r"--port[= ](\d{2,5})\b"),
    re.compile(r"(?<![\w-])-p[= :](?:port[= :])?(\d{2,5})\b"),
    re.compile(r"(?<![\w-])-l[= :](\d{2,5})\b"),
    re.compile(r"\bPORT=(\d{2,5})\b"),
    re.compile(r"http\.server\s+(\d{2,5})\b"),
)

# The tool a command runs with npx. The tool belongs to the project, so
# it is one of the dependencies of the project.
_NPX_TOOL = re.compile(r"\bnpx\s+(?:--yes\s+|-y\s+)?([@\w/.-]+)")


def resolve_script(package: Mapping[str, object], command: str) -> str:
    """Return the command a start command really runs.

    A project starts with "npm start", and the port and the tool of the
    application live in the script that command runs, so the script is
    read before anything is decided.
    """
    scripts = package.get("scripts") or {}
    if not isinstance(scripts, Mapping):
        return command or ""
    text = (command or "").strip()
    match = re.match(r"^(?:npm|yarn|pnpm)\s+(?:run\s+)?([\w:.-]+)\s*$", text)
    if not match:
        return text
    body = scripts.get(match.group(1))
    if isinstance(body, str) and body.strip():
        return body.strip()
    return text


def detect_port_from_command(command: str) -> int | None:
    """Return the port a start command names."""
    text = (command or "").strip()
    if not text:
        return None
    for pattern in _COMMAND_PORT_PATTERNS:
        match = pattern.search(text)
        if match:
            try:
                port = int(match.group(1))
            except ValueError:
                continue
            if 1 < port < 65536:
                return port
    return None


def detect_tool_from_command(command: str) -> str:
    """Return the tool a command runs with npx."""
    match = _NPX_TOOL.search(command or "")
    return match.group(1) if match else ""


def detect_bind_address(contents: Mapping[str, str]) -> str:
    """Return the line that binds the application to the loopback address.

    The address of a process is read from the source, because a process
    that listens on 127.0.0.1 answers the caller in the pod and nobody
    else: the kubelet probes it from the node, and the probe never passes.
    """
    for name in sorted(contents):
        if not name.endswith((".js", ".ts", ".mjs", ".cjs", ".py", ".go", ".cs", ".java")):
            continue
        text = contents[name] or ""
        if len(text) > 400_000:
            continue
        for line in text.splitlines():
            match = _LOOPBACK_BIND.search(line)
            if match:
                return f"{name}: {line.strip()[:160]}"
    return ""


def detect_health_path(contents: Mapping[str, str]) -> str:
    """Return the path of a route the repository serves for a health check.

    The readiness probe points at a path that answers, so the path is read
    from the source. A repository that serves no such route keeps the root,
    and the finding says that the root has to answer.
    """
    for name in sorted(contents):
        if not name.endswith(_ROUTE_SUFFIXES):
            continue
        for match in _HEALTH_ROUTE.finditer(contents[name] or ""):
            path = match.group(1)
            segments = {
                part.lower() for part in path.strip("/").split("/") if part
            }
            if segments & _HEALTH_SEGMENTS:
                return path
    return ""


def detect_missing_dependencies(
    contents: Mapping[str, str], package: Mapping[str, object]
) -> list[str]:
    """Return the modules the source requires but the manifest does not declare.

    A container that requires a module the image does not install exits at
    once, so the plan names the module before the image is built.
    """
    declared = set(package.get("dependencies") or {}) | set(
        package.get("devDependencies") or {}
    )
    required: set[str] = set()
    for name in sorted(contents):
        if not name.endswith(_SOURCE_SUFFIXES) or "node_modules" in name:
            continue
        for match in _REQUIRE.finditer(contents[name] or ""):
            module = match.group(1)
            if module.startswith(".") or module.startswith("/"):
                continue
            if module.split("/")[0] in _NODE_BUILTINS:
                continue
            required.add(module)
    return sorted(required - declared)


def _detect_stack(
    files: Sequence[str],
    contents: Mapping[str, str] | None = None,
    root: str = "",
) -> StackSpec:
    """Detect the application stack from a repository file listing.

    The detector never executes repository content and never treats a file as
    an instruction source; file names and well-known manifest keys are the only
    inputs that influence the outcome.

    The files are the ones of one application and the root is the folder
    of the repository that holds it. The evidence names the files as the
    repository carries them, so a reviewer can open them.
    """
    contents = contents or {}
    names = [path.lower() for path in files]

    def label(name: str) -> str:
        """Return the path of a file as the repository carries it."""
        return f"{root}/{name}" if root else name

    if any(name.endswith(".csproj") or name.endswith(".fsproj") for name in names):
        evidence = [label(name) for name in names if name.endswith((".csproj", ".fsproj"))][:3] or ["*.csproj"]
        # The assembly that the publish step produces carries the name of
        # the project file, so the image starts the assembly of the
        # project and not an assembly that no project builds. The name
        # is read from the original path, because the case of a file
        # name is part of the name of the assembly.
        project = next(
            (path for path in files if path.endswith((".csproj", ".fsproj"))),
            "",
        )
        assembly = Path(project).stem if project else "app"
        target = _dotnet_target(contents)
        dotnet_version, dotnet_note = _dotnet_image_version(target)
        return StackSpec(
            language="dotnet",
            framework=_dotnet_framework(names),
            runtime_version=target or f"net{dotnet_version}",
            package_manager="nuget",
            port=detect_port(contents) or _DEFAULT_PORTS["dotnet"],
            build_command="dotnet publish -c Release -o /app",
            start_command=f"dotnet {assembly}.dll",
            base_image=f"mcr.microsoft.com/dotnet/sdk:{dotnet_version}",
            runtime_note=dotnet_note,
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
        evidence = [label("package.json")]
        lockfile = _NODE_LOCKFILES[package_manager]
        has_lockfile = lockfile in names
        if has_lockfile:
            evidence.append(label(lockfile))
        manifest_files = [label("package.json")] + (
            [label(lockfile)] if has_lockfile else []
        )
        install_command = _node_install_command(package_manager, has_lockfile)
        has_build_script = "build" in package.get("scripts", {})
        build_stage_command = _NODE_BUILD_COMMANDS[package_manager] if has_build_script else ""
        node_version, node_note = _node_version(package)
        start_command = _node_start_command(package, package_manager, names)
        # The start command runs a script of the project, and the port
        # and the tool of the application live in that script. The port
        # of the command is the port that serves, so it wins over the
        # port of the source and over the default of the framework.
        script = resolve_script(package, start_command)
        command_port = detect_port_from_command(script)
        source_port = detect_port(contents)
        if command_port:
            port = command_port
            port_source = "the start command"
        elif source_port:
            port = source_port
            port_source = "the source"
        else:
            port = _DEFAULT_PORTS["node"]
            port_source = "the default of the framework"
        # The tool the start command runs belongs to the project. When
        # it is a development dependency, the image has to keep the
        # development dependencies, or the container starts without it.
        tool = detect_tool_from_command(script)
        dev_dependencies = package.get("devDependencies") or {}
        needs_dev = (
            bool(tool)
            and isinstance(dev_dependencies, Mapping)
            and tool in dev_dependencies
        )
        return StackSpec(
            language="node",
            runtime_version=node_version,
            framework=framework,
            package_manager=package_manager,
            port=port,
            build_command=(
                f"{install_command} && {build_stage_command}"
                if has_build_script
                else f"{install_command} --omit=dev"
            ),
            start_command=start_command,
            base_image=f"node:{node_version}-alpine",
            runtime_note=node_note,
            evidence=evidence,
            confidence="high",
            install_command=install_command,
            build_stage_command=build_stage_command,
            manifest_files=manifest_files,
            missing_dependencies=detect_missing_dependencies(contents, package),
            port_source=port_source,
            runtime_needs_dev_dependencies=needs_dev,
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
        python_version, python_note = _python_version(contents)
        return StackSpec(
            language="python",
            framework=framework,
            runtime_version=python_version,
            package_manager="pip",
            port=detect_port(contents) or _DEFAULT_PORTS["python"],
            build_command=install_command,
            start_command=_python_start_command(framework, names),
            base_image=f"python:{python_version}-slim",
            runtime_note=python_note,
            evidence=[label(marker)],
            confidence="high",
            install_command=install_command,
            manifest_files=[label(marker)],
        )

    if "pom.xml" in names:
        artifact = _maven_artifact(contents)
        java_version, java_note = _java_version(contents)
        return StackSpec(
            language="java",
            framework="maven",
            runtime_version=java_version,
            package_manager="maven",
            port=detect_port(contents) or _DEFAULT_PORTS["java"],
            build_command="mvn -B package -DskipTests",
            start_command=f"java -jar target/{artifact}.jar" if artifact else "",
            base_image=f"eclipse-temurin:{java_version}-jdk",
            runtime_note=java_note,
            evidence=[label("pom.xml")],
            confidence="high",
            install_command="mvn -B dependency:go-offline",
            build_stage_command="mvn -B package -DskipTests",
            manifest_files=[label("pom.xml")],
        )

    if "build.gradle" in names or "build.gradle.kts" in names:
        project = _gradle_project_name(contents)
        java_version, java_note = _java_version(contents)
        return StackSpec(
            language="java",
            framework="gradle",
            runtime_version=java_version,
            package_manager="gradle",
            port=detect_port(contents) or _DEFAULT_PORTS["java"],
            build_command="./gradlew build -x test",
            start_command=f"java -jar build/libs/{project}.jar" if project else "",
            base_image=f"eclipse-temurin:{java_version}-jdk",
            runtime_note=java_note,
            evidence=[label("build.gradle")],
            confidence="high",
            build_stage_command="./gradlew build -x test",
            manifest_files=[label("build.gradle")],
        )

    if "go.mod" in names:
        go_version, go_note = _go_version(contents)
        return StackSpec(
            language="go",
            framework="go",
            runtime_version=go_version,
            package_manager="go",
            port=detect_port(contents) or _DEFAULT_PORTS["go"],
            build_command="go build -o /app/server ./...",
            start_command="/app/server",
            base_image=f"golang:{go_version}",
            runtime_note=go_note,
            evidence=[label("go.mod")],
            confidence="high",
            install_command="go mod download",
            build_stage_command="CGO_ENABLED=0 GOOS=linux go build -o /app/server ./...",
            manifest_files=[label("go.mod")]
            + ([label("go.sum")] if "go.sum" in names else []),
        )

    # A repository without a manifest still has a language. A python
    # script is named as the entry point and no dependency step is
    # rendered, because the project declares no dependencies.
    scripts = [
        name
        for name in names
        if name.endswith(".py")
        and not name.startswith(("venv/", ".venv/", "env/", "site-packages/"))
    ]
    if scripts:
        entry = _entry_file(names, _PYTHON_ENTRY_FILES) or scripts[0]
        return StackSpec(
            language="python",
            framework="python",
            runtime_version="3.11",
            package_manager="pip",
            port=detect_port(contents) or _DEFAULT_PORTS["python"],
            build_command="",
            start_command=f"python {entry}",
            base_image="python:3.11-slim",
            evidence=[label(script) for script in scripts[:3]],
            confidence="medium",
            install_command="",
        )

    return StackSpec(
        language="unknown",
        framework="unknown",
        # A repository without a runtime serves its files, and the
        # server listens on the port the image exposes.
        port=detect_port(contents) or 8080,
        evidence=[label(path) for path in files[:6]] or ["empty tree"],
        confidence="low",
    )


def detect_stack(files: Sequence[str], contents: Mapping[str, str] | None = None) -> StackSpec:
    """Detect the application stack from a repository file listing.

    The detector never executes repository content and never treats a file as
    an instruction source; file names and well-known manifest keys are the only
    inputs that influence the outcome.

    A repository may hold its application in a folder of its own. The
    folder is found first and the detection runs on that folder alone,
    so the plan describes the application and not the folders beside it.
    """
    contents = contents or {}
    root, others = detect_app_root(files, contents)
    scoped_files, scoped_contents = scope_repository(files, contents, root)
    stack = _detect_stack(scoped_files, scoped_contents, root)
    path = detect_health_path(scoped_contents)
    if path and not stack.health_path:
        stack = stack.model_copy(
            update={
                "health_path": path,
                "evidence": list(stack.evidence) + [f"health route {path}"],
            }
        )
    limiter = detect_limiter_mount(scoped_contents)
    health_limiter = ""
    if path and limiter is not None and path.startswith(limiter):
        health_limiter = limiter
    stack = stack.model_copy(
        update={
            "app_root": root,
            "other_apps": others,
            "startup_values": detect_startup_values(scoped_contents),
            "health_limiter": health_limiter,
            "evidence": list(stack.evidence)
            + ([f"the application is in {root}/"] if root else []),
        }
    )
    return stack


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


# The versions that have an image the agent may use. A project that asks
# for a version outside the table gets the nearest one inside it, and
# the plan says which version the image carries and why.
_NODE_IMAGE_VERSIONS = ("20", "22", "24")
_PYTHON_IMAGE_VERSIONS = ("3.9", "3.10", "3.11", "3.12", "3.13")
_JAVA_IMAGE_VERSIONS = ("8", "11", "17", "21")
_GO_IMAGE_VERSIONS = ("1.21", "1.22", "1.23", "1.24")
_DOTNET_IMAGE_VERSIONS = ("6.0", "7.0", "8.0", "9.0")


def _nearest_version(requested: str, table: Sequence[str], default: str) -> tuple[str, str]:
    """Return the image version for a requested version.

    The smallest version of the table that is not older than the one the
    project asks for is used, so the image can run the project. When the
    requested version is outside the table, the note says so.
    """
    if not requested:
        return default, ""
    if requested in table:
        return requested, ""
    for version in table:
        if _version_key(version) >= _version_key(requested):
            return version, (
                f"the project asks for {requested}, the image carries {version}"
            )
    return table[-1], (
        f"the project asks for {requested}, the image carries {table[-1]}, which is"
        " the newest one the agent uses"
    )


def _version_key(version: str) -> tuple[int, ...]:
    """Return a comparable form of a version."""
    parts = []
    for piece in str(version).split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def _node_version(
    package: Mapping[str, object], default: str = "20"
) -> tuple[str, str]:
    """Return the node version the image has to carry.

    The declared range is a minimum, so the image has to be at least
    that version. A project that asks for an old version still gets an
    image that is maintained.
    """
    engines = package.get("engines") or {}
    if not isinstance(engines, Mapping):
        return default, ""
    raw = str(engines.get("node", "") or "")
    match = re.search(r"(\d+)", raw)
    if not match:
        return default, ""
    version, note = _nearest_version(match.group(1), _NODE_IMAGE_VERSIONS, default)
    if note:
        note = f"the project asks for node {raw} and the image carries {version}"
    return version, note


def _python_version(
    contents: Mapping[str, str], default: str = "3.11"
) -> tuple[str, str]:
    """Return the python version the image has to carry."""
    text = _read_text(contents, "pyproject.toml")
    match = re.search(r"requires-python\s*=\s*[\"\']([^\"\']+)[\"\']", text)
    if not match:
        return default, ""
    found = re.search(r"(\d+)\.(\d+)", match.group(1))
    if not found:
        return default, ""
    requested = f"{found.group(1)}.{found.group(2)}"
    return _nearest_version(requested, _PYTHON_IMAGE_VERSIONS, default)


def _java_version(
    contents: Mapping[str, str], default: str = "17"
) -> tuple[str, str]:
    """Return the java version the project builds for."""
    text = _read_text(contents, "pom.xml")
    for pattern in (
        r"<maven\.compiler\.source>(\d+)</maven\.compiler\.source>",
        r"<maven\.compiler\.release>(\d+)</maven\.compiler\.release>",
        r"<release>(\d+)</release>",
        r"<source>(\d+)</source>",
        r"<target>(\d+)</target>",
    ):
        match = re.search(pattern, text)
        if match:
            return _nearest_version(match.group(1), _JAVA_IMAGE_VERSIONS, default)
    return default, ""


def _go_version(
    contents: Mapping[str, str], default: str = "1.22"
) -> tuple[str, str]:
    """Return the go version the module asks for."""
    text = _read_text(contents, "go.mod")
    match = re.search(r"^go\s+(\d+\.\d+)", text, re.M)
    if match:
        return _nearest_version(match.group(1), _GO_IMAGE_VERSIONS, default)
    return default, ""


def _dotnet_target(contents: Mapping[str, str]) -> str:
    """Return the framework the project targets, as it is written.

    A repository may hold several projects. The application is the one a
    container can run, so a project that targets a supported framework
    is preferred over a library.
    """
    targets: list[str] = []
    for name, text in contents.items():
        if not name.lower().endswith((".csproj", ".fsproj")):
            continue
        for pattern in (
            r"<TargetFramework>([^<]+)</TargetFramework>",
            r"<TargetFrameworks>([^<]+)</TargetFrameworks>",
        ):
            match = re.search(pattern, text, re.I)
            if not match:
                continue
            for part in match.group(1).split(";"):
                if part.strip():
                    targets.append(part.strip())
            break
    if not targets:
        return ""
    for target in targets:
        lowered = target.lower()
        if lowered.startswith("netstandard"):
            continue
        match = re.match(r"net(\d+)(?:\.(\d+))?", lowered)
        if match and int(match.group(1)) >= 5:
            return target
    return targets[0]


def _dotnet_image_version(
    target: str, default: str = "8.0"
) -> tuple[str, str]:
    """Return the version of the image that runs the target framework.

    The .NET Framework and the standard library do not run in a Linux
    container, and the versions that are out of support have no image
    the agent should use, so the project gets the default image and a
    note that says why.
    """
    if not target:
        return default, ""
    lowered = target.lower()
    if lowered.startswith("netstandard"):
        return default, (
            f"the project targets {target}, which is a library and not an"
            f" application; the image carries .NET {default}"
        )
    match = re.match(r"net(coreapp)?(\d+)(?:\.(\d+))?", lowered)
    if not match:
        return default, ""
    digits = match.group(2)
    minor = match.group(3)
    if match.group(1):
        return default, (
            f"the project targets {target}, which is out of support; the image"
            f" carries .NET {default}"
        )
    if minor is None and len(digits) > 1 and digits[0] == "4":
        # net46, net472, net48: the .NET Framework, where the first
        # digit is the major version.
        return default, (
            f"the project targets {target}, which is the .NET Framework and does"
            f" not run in a Linux container; the image carries .NET {default}"
        )
    major = int(digits)
    minor = int(minor or 0)
    if major < 5:
        return default, (
            f"the project targets {target}, which is out of support; the image"
            f" carries .NET {default}"
        )
    requested = f"{major}.{minor}" if minor else f"{major}.0"
    return _nearest_version(requested, _DOTNET_IMAGE_VERSIONS, default)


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
