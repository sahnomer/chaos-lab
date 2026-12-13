#!/usr/bin/env bash
# Bring up the local chaos-lab: k3d cluster + kube-prometheus-stack + Loki + Alloy.
# Idempotent: re-running upgrades the releases in place and skips cluster creation.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLUSTER_NAME="${CLUSTER_NAME:-chaos-lab}"
NAMESPACE="${MONITORING_NAMESPACE:-monitoring}"
HELM_TIMEOUT="${HELM_TIMEOUT:-10m}"

# Pinned chart versions (bump deliberately, never float).
KPS_CHART_VERSION="94.7.1"   # prometheus-community/kube-prometheus-stack (operator v0.95.2)
LOKI_CHART_VERSION="7.7.0"   # grafana/loki (Loki 3.6.20)
ALLOY_CHART_VERSION="1.16.0" # grafana/alloy (Alloy v1.22.0)

PROM_REPO="https://prometheus-community.github.io/helm-charts"
GRAFANA_REPO="https://grafana.github.io/helm-charts"

log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }

require() {
  for bin in "$@"; do
    command -v "$bin" >/dev/null 2>&1 || { echo "error: '$bin' is required but not installed" >&2; exit 1; }
  done
}

require k3d kubectl helm docker

if k3d cluster get "$CLUSTER_NAME" >/dev/null 2>&1; then
  log "k3d cluster '$CLUSTER_NAME' already exists; reusing it"
  k3d kubeconfig merge "$CLUSTER_NAME" --kubeconfig-merge-default --kubeconfig-switch-context >/dev/null
else
  log "creating k3d cluster '$CLUSTER_NAME'"
  k3d cluster create "$CLUSTER_NAME" --config "$SCRIPT_DIR/k3d-config.yaml"
fi

KUBE_CONTEXT="k3d-$CLUSTER_NAME"
kubectl --context "$KUBE_CONTEXT" create namespace "$NAMESPACE" --dry-run=client -o yaml \
  | kubectl --context "$KUBE_CONTEXT" apply -f -

# --repo avoids mutating the user's global `helm repo` list.
log "installing kube-prometheus-stack $KPS_CHART_VERSION"
helm upgrade --install kps kube-prometheus-stack \
  --kube-context "$KUBE_CONTEXT" \
  --repo "$PROM_REPO" --version "$KPS_CHART_VERSION" \
  --namespace "$NAMESPACE" \
  --values "$SCRIPT_DIR/values/kube-prometheus-stack.yaml" \
  --wait --timeout "$HELM_TIMEOUT"

log "installing loki $LOKI_CHART_VERSION"
helm upgrade --install loki loki \
  --kube-context "$KUBE_CONTEXT" \
  --repo "$GRAFANA_REPO" --version "$LOKI_CHART_VERSION" \
  --namespace "$NAMESPACE" \
  --values "$SCRIPT_DIR/values/loki.yaml" \
  --wait --timeout "$HELM_TIMEOUT"

log "installing alloy $ALLOY_CHART_VERSION"
helm upgrade --install alloy alloy \
  --kube-context "$KUBE_CONTEXT" \
  --repo "$GRAFANA_REPO" --version "$ALLOY_CHART_VERSION" \
  --namespace "$NAMESPACE" \
  --values "$SCRIPT_DIR/values/alloy.yaml" \
  --wait --timeout "$HELM_TIMEOUT"

log "applying chaos-lab monitoring manifests"
kubectl --context "$KUBE_CONTEXT" apply -f "$SCRIPT_DIR/manifests/"

cat <<MSG

chaos-lab is up (context: $KUBE_CONTEXT)
  Grafana     http://localhost:3000   (admin / chaos-lab)
  Prometheus  http://localhost:9090
  Loki        kubectl --context $KUBE_CONTEXT -n $NAMESPACE port-forward svc/loki 3100:3100

Next: make image lab-load-image, then chaosctl inject <scenario> --variant <v>
MSG
