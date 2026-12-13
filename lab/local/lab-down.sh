#!/usr/bin/env bash
# Tear down the local chaos-lab. Deletes the whole k3d cluster (and its volumes).
set -euo pipefail

CLUSTER_NAME="${CLUSTER_NAME:-chaos-lab}"

command -v k3d >/dev/null 2>&1 || { echo "error: 'k3d' is required but not installed" >&2; exit 1; }

if k3d cluster get "$CLUSTER_NAME" >/dev/null 2>&1; then
  echo "==> deleting k3d cluster '$CLUSTER_NAME'"
  k3d cluster delete "$CLUSTER_NAME"
else
  echo "==> k3d cluster '$CLUSTER_NAME' does not exist; nothing to do"
fi
