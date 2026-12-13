#!/usr/bin/env bash
# Import the locally built faulty-app image into the k3d cluster nodes, so
# manifests can use `image: faulty-app:0.1.0` with imagePullPolicy IfNotPresent.
set -euo pipefail

CLUSTER_NAME="${CLUSTER_NAME:-chaos-lab}"
IMAGE="${IMAGE:-faulty-app:0.1.0}"

command -v k3d >/dev/null 2>&1 || { echo "error: 'k3d' is required but not installed" >&2; exit 1; }
docker image inspect "$IMAGE" >/dev/null 2>&1 || {
  echo "error: image '$IMAGE' not found locally; build it first (make image)" >&2
  exit 1
}

echo "==> importing $IMAGE into k3d cluster '$CLUSTER_NAME'"
k3d image import "$IMAGE" -c "$CLUSTER_NAME"
