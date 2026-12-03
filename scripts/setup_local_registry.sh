#!/usr/bin/env bash
# Local container registry for the kind cluster.
#
# The registry runs as a container on the same machine as the cluster. The
# nodes reach it through a containerd mirror, so an image pushed to
# localhost:5000 is pulled by the cluster under exactly the same name.

set -euo pipefail

REGISTRY_NAME="${REGISTRY_NAME:-kind-registry}"
REGISTRY_PORT="${REGISTRY_PORT:-5000}"
CLUSTER_NAME="${CLUSTER_NAME:-kind-deploy-agent}"
CONFIG_FILE="${CONFIG_FILE:-kind-config.yaml}"

echo "==> writing ${CONFIG_FILE}"
cat > "${CONFIG_FILE}" <<YAML
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
containerdConfigPatches:
- |-
  [plugins."io.containerd.grpc.v1.cri".registry.mirrors."localhost:${REGISTRY_PORT}"]
    endpoint = ["http://${REGISTRY_NAME}:5000"]
YAML

if kind get clusters 2>/dev/null | grep -qx "${CLUSTER_NAME}"; then
  echo "==> cluster ${CLUSTER_NAME} already exists, keeping it"
  echo "    a cluster that was created without ${CONFIG_FILE} cannot pull from the"
  echo "    registry. Recreate it with:"
  echo "        kind delete cluster --name ${CLUSTER_NAME}"
else
  echo "==> creating the cluster ${CLUSTER_NAME}"
  kind create cluster --name "${CLUSTER_NAME}" --config "${CONFIG_FILE}"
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
echo "      --service hello-world --namespace apps --image-repository helloworld \\"
echo "      --registry localhost:${REGISTRY_PORT} --output plan.json"
echo
echo "    deploy-agent local-deploy --plan plan.json --cluster ${CLUSTER_NAME}"
