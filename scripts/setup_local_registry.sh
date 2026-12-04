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
echo "Plan and deploy against it:"
echo
echo "    deploy-agent plan --repo https://bitbucket.org/oumacavin/hello-world \\"
echo "      --target local \\"
echo "      --service hello-world --namespace apps --image-repository helloworld \\"
echo "      --registry localhost:${REGISTRY_PORT} --registry-endpoint local-registry \\"
echo "      --output plan.json"
echo
echo "    deploy-agent local-deploy --plan plan.json --cluster ${CLUSTER_NAME}"
