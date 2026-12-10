# The contract of the artifacts

## The container file

- The header says it is generated and has to be reviewed.
- The build context is the root of the repository, so the container file
  copies the folder of the application and nothing else. A repository that
  holds more than one application builds the one the plan names.
- A builder stage installs the dependencies; a runtime stage carries only
  what the application needs at runtime.
- The install step is pinned with the lock file when the repository has one
  (`npm ci`), and is a plain install when it has none. A pinned install
  against a repository without a lock file fails.
- The runtime stage runs as a non-root user (`USER node`, `USER app`,
  `USER nonroot:nonroot`). A container that runs as root turns an
  application bug into a compromise of the machine.
- `EXPOSE` the port the application listens on, and set `PORT` to the same
  number, so the application and the manifest agree.
- The start command is in the exec form and names a file the repository
  carries. When no start command was found, the file says so instead of
  starting something that does not exist.
- The build step is rendered only when the project defines one. Inventing
  `npm run build` for a project that has no build script fails the build.

Per stack, in short:

| Stack | Install | Build | Runtime stage |
| --- | --- | --- | --- |
| node | npm ci / npm install | npm run build when it exists | prune dev dependencies, USER node |
| python | pip install -r requirements.txt | none | useradd app, USER app |
| dotnet | dotnet restore | dotnet publish -c Release -o /app | aspnet image, USER app |
| java-maven | mvn -B dependency:go-offline | mvn -B package -DskipTests | temurin jre, java -jar app.jar |
| java-gradle | ./gradlew dependencies | ./gradlew build -x test | temurin jre, java -jar app.jar |
| go | go mod download | CGO_ENABLED=0 go build -o /app/server ./... | distroless, USER nonroot:nonroot |

## The pipeline

```yaml
trigger:
  branches:
    include: [ <branch> ]
pr:
  branches:
    include: [ <branch> ]

resources:
  repositories:
    - repository: source
      type: bitbucket
      endpoint: <source service connection>
      name: <owner>/<repository>
      ref: refs/heads/<branch>
```

- The definition lives in a workspace repository the organisation can read,
  and Azure DevOps is pointed at it by path. It is published before the
  pipeline is created.
- The stage checks out two things: `self` for the generated artifacts and
  `source` for the application, and copies the source next to the generated
  container file, because the build context needs both.
- `persistCredentials: false` on every checkout. A credential that stays in
  the working directory outlives the job.
- `Docker@2` runs twice: `login` with the registry service connection,
  then `buildAndPush` with the image repository and the tag.
- The deploy stage declares `dependsOn: Build` and `condition:
  succeeded()`, and applies the manifests with `KubernetesManifest@1`,
  `action: deploy`, `forceUpdate: true`, in the namespace of the
  environment.

## The manifests

The workload:

```yaml
spec:
  replicas: 2
  selector: { matchLabels: { app: <service> } }
  template:
    spec:
      containers:
        - name: <service>
          image: <registry>/<image>:<tag>
          imagePullPolicy: IfNotPresent
          ports: [ { containerPort: <port> } ]
          env: [ { name: PORT, value: "<port>" } ]
          readinessProbe: { httpGet: { path: <health route>, port: <port> } }
          livenessProbe:  { httpGet: { path: <health route>, port: <port> } }
          resources:
            requests: { cpu: 100m, memory: 256Mi }
            limits: { memory: 512Mi }
```

- The probe is `httpGet` on the health route the repository serves, and
  `tcpSocket` on the port when it serves none.
- The readiness probe is quicker than the liveness probe (5s/10s against
  15s/20s), so a slow start is not mistaken for a dead application.
- The memory limit is a limit and not only a request, so a leaking
  application is stopped instead of taking the node with it.
- The image reference carries the registry the pipeline pushed to. Without
  the registry in the reference, the cluster pulls a name it cannot
  resolve.
- The Service is `ClusterIP` and exposes port 80 to the container port.
- The values the application reads before it serves come from a secret of the
  namespace. The workload names the secret and the key, the key is optional so
  a missing value is reported by the application itself, and no value is ever
  written into the manifest. The secret itself is not an artifact: the
  operator creates it, so an apply of the manifests never wipes the values
  that are already there.
- The Ingress exists only when a host is published, and it carries
  `nginx.ingress.kubernetes.io/ssl-redirect: "false"` so a plain HTTP
  address stays reachable.

## The server that serves the files

A repository without a runtime serves the files it carries. The image of that
server listens on 8080 out of the box, so the configuration of the server is
an artifact of its own, and it listens on the port the plan states. A plan
that names 5000 and an image that listens on 8080 is a deployment whose probe
waits for an answer that never comes.

## The build context

The context of the build is the whole repository, so the image carries
everything the repository has unless a `.dockerignore` says otherwise:

```text
.env
.env.*
*.local
.git
.github/
azure-pipelines*.yml
node_modules/
```

The `.dockerignore` is one of the artifacts of the plan, so the
exclusion travels with the build. It excludes the environment files at every
depth, the installed dependencies, and the other applications of the
repository. The descriptor of a deployment to another provider (fly.toml,
railway.toml, render.yaml, vercel.json, netlify.toml, heroku.yml, Procfile)
stays out as well: it holds the credentials of that provider, and the image
needs none of it.

Two rules decide what stays in:

- A file that carries a credential never stays in. An `.env`, or an
  `.env.example` with a live key, is copied into a layer that every node
  that pulls the image can read.
- A file the application never serves does not stay in either. A repository
  that holds a static site next to the API carries its images into the
  image, and the API serves none of them.

The context is the part of the image an operator forgets: it is invisible
in the layer list of the final image, and it is readable by everyone who
can pull it.

## Naming

- Every name is a DNS-1123 name: lowercase letters, digits and dashes, and
  it starts and ends with a letter or a digit. An underscore is refused by
  the API server at apply time, which is the worst moment to learn it.
- The service name names the workload, the service, the image repository
  (when no other name is given) and the label the observation finds the
  pods with. The namespace and the service name together are the identity
  of the workload: the same pair is an update, a different name is a second
  workload beside the first one.
