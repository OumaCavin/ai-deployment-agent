#!/usr/bin/env bash
# Local container registry for the kind cluster.
#
# The registry runs as a container on the same machine as the cluster. The
# nodes reach it through a containerd mirror, so an image pushed to
# localhost:5000 is pulled by the cluster under exactly the same name.
#
# The script is safe to run more than once. A cluster that already carries the
# mirror is kept. A cluster that cannot pull from the registry is recreated,
# after asking, because that removes the workloads on it.

set -euo pipefail

REGISTRY_NAME="${REGISTRY_NAME:-kind-registry}"
REGISTRY_PORT="${REGISTRY_PORT:-5000}"
CLUSTER_NAME="${CLUSTER_NAME:-kind-deploy-agent}"
CONFIG_FILE="${CONFIG_FILE:-kind-config.yaml}"
ASSUME_YES="${ASSUME_YES:-0}"

# Stop before anything is created when a tool is missing, and say how to get
# it. A half prepared cluster is harder to recover from than a clean refusal.
require() {
  local program="$1"
  shift
  if command -v "${program}" >/dev/null 2>&1; then
    return 0
  fi
  echo "error: ${program} is not installed." >&2
  echo "       install it with:" >&2
  for line in "$@"; do
    echo "           ${line}" >&2
  done
  exit 1
}

require docker \
  "Install Docker Engine or Docker Desktop, then start it." \
  "https://docs.docker.com/engine/install/"
require kind \
  "curl -Lo ./kind https://kind.sigs.k8s.io/dl/latest/kind-linux-amd64" \
  "chmod +x ./kind" \
  "sudo mv ./kind /usr/local/bin/"
require kubectl \
  "KUBECTL_VERSION=\$(curl -sL https://dl.k8s.io/release/stable.txt)" \
  "curl -LO https://dl.k8s.io/release/\${KUBECTL_VERSION}/bin/linux/amd64/kubectl" \
  "sudo install -o root -g root -m 0755 kubectl /usr/local/bin/kubectl"

cluster_exists() {
  kind get clusters 2>/dev/null | grep -qx "${CLUSTER_NAME}"
}

# Every node needs the mirror, otherwise the deployment waits for a pull that
# never finds the image.
mirror_present() {
  local node
  for node in $(kind get nodes --name "${CLUSTER_NAME}" 2>/dev/null); do
    if ! docker exec "${node}" grep -q "localhost:${REGISTRY_PORT}" \
      /etc/containerd/config.toml 2>/dev/null; then
      return 1
    fi
  done
  return 0
}

write_config() {
  echo "==> writing ${CONFIG_FILE}"
  cat > "${CONFIG_FILE}" <<YAML
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
containerdConfigPatches:
- |-
  [plugins."io.containerd.grpc.v1.cri".registry.mirrors."localhost:${REGISTRY_PORT}"]
    endpoint = ["http://${REGISTRY_NAME}:5000"]
YAML
}

create_cluster() {
  echo "==> creating the cluster ${CLUSTER_NAME}"
  kind create cluster --name "${CLUSTER_NAME}" --config "${CONFIG_FILE}"
}

write_config

if cluster_exists; then
  if mirror_present; then
    echo "==> cluster ${CLUSTER_NAME} already pulls from the registry, keeping it"
  else
    echo "==> cluster ${CLUSTER_NAME} was created without the registry mirror"
    if [ "${ASSUME_YES}" != "1" ]; then
      read -r -p "    recreate it? this removes the workloads on it [y/N] " answer
      case "${answer}" in
        y | Y | yes | YES) ;;
        *)
          echo "    leaving the cluster as it is."
          echo "    The deployment cannot pull the image from the registry."
          exit 1
          ;;
      esac
    fi
    kind delete cluster --name "${CLUSTER_NAME}"
    create_cluster
  fi
else
  create_cluster
fi

echo "==> starting the registry on port ${REGISTRY_PORT}"
if docker ps -a --format '{{.Names}}' | grep -qx "${REGISTRY_NAME}"; then
  docker start "${REGISTRY_NAME}" >/dev/null 2>&1 || true
else
  docker run -d --restart=always \
    -p "127.0.0.1:${REGISTRY_PORT}:5000" \
    --name "${REGISTRY_NAME}" registry:2 >/dev/null
fi

echo "==> connecting the registry to the kind network"
docker network connect kind "${REGISTRY_NAME}" 2>/dev/null || true

echo
echo "The registry answers on localhost:${REGISTRY_PORT}."
echo
echo "What to do next, in order."
echo
cat <<STEPS

1. Put the path in the environment file, so nothing has to be repeated on
   the command line and the portal knows the cluster. The file is .env next
   to the agent and is never committed:

       DEPLOY_AGENT_LOCAL_CLUSTER=${CLUSTER_NAME}
       DEPLOY_AGENT_LOCAL_NAMESPACE=apps
       DEPLOY_AGENT_LOCAL_REGISTRY=localhost:${REGISTRY_PORT}

2. Plan the deployment. The name of the workload comes from the name of the
   repository and the namespace from the path, so only the address of the
   repository is needed. State --service, --namespace or --image-repository
   when the application needs another name.

       deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world --target local --registry localhost:${REGISTRY_PORT} --output plan.json

   Read the findings of the plan before you deploy. They name what the
   repository is missing, such as a module the manifest does not declare,
   and that is a fault of the application that no image can repair.

3. Deploy it. The agent builds the image, pushes it to the registry,
   applies the manifests, opens the tunnel and waits for the application to
   answer:

       deploy-agent local-deploy --plan plan.json --cluster ${CLUSTER_NAME} --output job.json

   It ends with the address that works and the command that stops the
   tunnel:

       The application answers at http://localhost:8080
       the tunnel that carries it runs until you stop it: kill 4321

4. Read the workload. This is where a failed deployment explains itself:
   the state of the pods, the events, the logs of the container and the
   actions that would fix it.

       deploy-agent observe --job job.json --plan plan.json --output job.json

5. Verify the deployment: the workload answers on the address and the
   artifacts pass the practices of the platform.

       deploy-agent verify --plan plan.json --url http://localhost:8080/

6. Give it a public address, so somebody without access to this machine can
   open it. This needs ngrok, once, and it needs no root:

       curl -s https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-amd64.zip -o /tmp/ngrok.zip
       unzip -q /tmp/ngrok.zip -d "\$HOME/.local/bin" && chmod +x "\$HOME/.local/bin/ngrok"
       export PATH="\$HOME/.local/bin:\$PATH"

   A free account is enough at https://dashboard.ngrok.com, and the token
   belongs to the configuration of ngrok, never to this repository:

       ngrok config add-authtoken <your token>

   Then open the tunnel and read the address it publishes:

       ./scripts/setup_ngrok.sh
       deploy-agent public-url

   Stop the tunnel when it is not needed any more:

       ./scripts/setup_ngrok.sh --stop

7. Ask the advisory model what the plan misses. It reads the rules of the
   agent and reviews the plan against them. This needs the four Azure
   OpenAI values in the environment file, and the answer changes nothing
   that is deployed:

       deploy-agent guidance --plan plan.json

8. Or drive the same thing from the browser, where the plan, the findings
   and the prompts of the agent are panels:

       deploy-agent serve --host 127.0.0.1 --port 8000

When something is wrong, this says what the agent found:

       deploy-agent doctor
STEPS
