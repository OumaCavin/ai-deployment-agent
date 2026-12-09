# Stack detection

The facts below come from the repository, never from its name. A repository
called `frontend` may hold a .NET service, and a manifest with a `main`
script may not be the entry point the image should start.

## Files to read

| Stack | Manifest | Entry point to read |
| --- | --- | --- |
| node | package.json | server.js, app.js, index.js, src/index.js, the `main` field |
| python | requirements.txt, pyproject.toml, Pipfile | app.py, main.py, wsgi.py, src/<module>/__init__.py |
| dotnet | *.csproj, *.sln | Program.cs, Startup.cs |
| java-maven | pom.xml | the main class in src/main/java |
| java-gradle | build.gradle, build.gradle.kts | the main class in src/main/java |
| go | go.mod | main.go, cmd/*/main.go |

Match the file names case-insensitively: `Server.js` and `SERVER.JS` are
the same file, and a miss here means the start command is never read.

## The facts to extract

| Fact | Where it comes from |
| --- | --- |
| runtime version | `engines.node`, `requires-python`, `TargetFramework`, `maven.compiler.release`, the `go` directive, the runtime of a project file |
| package manager | the lock file that is present (package-lock.json, yarn.lock, pnpm-lock.yaml, poetry.lock, uv.lock, packages.lock.json, gradle.lockfile) |
| install command | the package manager and the lock file: `npm ci` when a lock file exists, `npm install` when it does not; `pip install --no-cache-dir -r requirements.txt`; `dotnet restore`; `mvn -B dependency:go-offline`; `./gradlew build -x test`; `go mod download` |
| build command | the build script of the manifest, when the project defines one. `npm run build` exists in many projects and is empty in more; do not invent one |
| start command | the start script of the manifest (`npm start`, `node server.js`, `python app.py`, `dotnet <Assembly>.dll`, `java -jar app.jar`, `./server`) |
| port | the code, not the convention: `process.env.PORT || 3000`, `PORT = 3000`, `server.port`, `ASPNETCORE_URLS`, the port the application server binds |
| health route | the route the source registers: `app.get('/api/health')`, `app.MapGet("/health")`, `@app.route('/health')`, `HandleFunc("/health", ...)`. The repository may serve none |
| declared dependencies | the manifest: dependencies, devDependencies, the packages the manifest lists |
| required dependencies | the entry point: every `require(...)`, `from ... import` and `using ...` that names a package |

## Base images

| Stack | Builder | Runtime |
| --- | --- | --- |
| node | node:<version>-alpine | the same image, with `npm prune --omit=dev` |
| python | python:3.11-slim | the same image, with an `app` user of uid 1000 |
| dotnet | mcr.microsoft.com/dotnet/sdk:<version> | mcr.microsoft.com/dotnet/aspnet:<version> |
| java-maven | maven:3.9-eclipse-temurin-<version> | eclipse-temurin:<version>-jre |
| java-gradle | gradle:8.7-jdk<version> | eclipse-temurin:<version>-jre |
| go | golang:<version> | gcr.io/distroless/static-debian12 |

The tag carries the version the project asks for. When the project asks for
a range (`>=18.0.0`), say so in the plan as a note, and pick a concrete
version that satisfies it.

## The dependency check

Compare the packages the entry point requires with the packages the manifest
declares. A package the source requires and the manifest does not declare is
a finding, and it is a finding about the *application*, not about the image:
the container exits at once, and the image is built successfully.

The same check catches the inverse: a module the manifest declares and the
source never uses is harmless, and worth no finding.

## The port and the probe

The port of the container and the port of the service are different numbers:
the application listens on its own port inside the container, and the Service
exposes port 80 in front of it. A probe that points at the wrong one keeps
the pod from ever becoming ready, and the deployment looks alive while it is
not.
