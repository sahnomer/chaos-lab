#!/usr/bin/env bash
# Build faulty-app:<tag>-amd64-k3d, the local stand-in for crashloop-startup/exec-format-error.
#
# Why not just import the amd64 image? On Docker Desktop (and so k3d on a Mac) a genuine
# amd64 image cannot produce "exec format error" on arm64 nodes:
#   * `k3d image import` of an amd64-only image leaves it unusable on arm64 nodes and the
#     kubelet falls back to pulling it from Docker Hub (ErrImagePull);
#   * pulled from a registry it would run, because Docker Desktop registers Rosetta/QEMU
#     binfmt_misc handlers for x86-64 inside every container.
# So we take the real amd64 binary and change only its 2-byte ELF e_machine field
# (offset 18) from x86-64 (0x3e) to SPARC V9 (0x2b), which no handler claims. The kernel
# returns ENOEXEC and runc logs "exec /usr/local/bin/faulty-app: exec format error",
# exactly like a Graviton node running an amd64 binary. The image is labelled arm64 so the
# import into arm64 k3d nodes succeeds.
set -euo pipefail

IMAGE="${IMAGE:-faulty-app}"
TAG="${TAG:-0.1.0}"
SRC="${IMAGE}:${TAG}-amd64"         # genuine single-arch amd64 build (make image-amd64)
BASE="${IMAGE}:${TAG}"              # native image, provides the distroless base layers
OUT="${IMAGE}:${TAG}-amd64-k3d"

for img in "$SRC" "$BASE"; do
  docker image inspect "$img" >/dev/null 2>&1 || {
    echo "error: image '$img' not found; run 'make image image-amd64' first" >&2
    exit 1
  }
done

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cid="$(docker create --platform linux/amd64 "$SRC")"
docker cp "$cid:/usr/local/bin/faulty-app" "$work/faulty-app" >/dev/null
docker rm "$cid" >/dev/null

machine="$(od -An -tx1 -j18 -N2 "$work/faulty-app" | tr -d ' \n')"
if [[ "$machine" != "3e00" ]]; then
  echo "error: expected an x86-64 ELF (e_machine 3e00), got '$machine'" >&2
  exit 1
fi
printf '\x2b\x00' | dd of="$work/faulty-app" bs=1 seek=18 conv=notrunc status=none

cat >"$work/Dockerfile" <<DOCKERFILE
FROM ${BASE}
COPY --chmod=0755 faulty-app /usr/local/bin/faulty-app
LABEL org.opencontainers.image.description="faulty-app amd64 binary with a foreign ELF machine id: reproduces exec format error on emulation-enabled hosts"
DOCKERFILE

echo "==> building $OUT"
docker build -q -t "$OUT" "$work" >/dev/null
echo "==> $OUT built (expected: 'exec /usr/local/bin/faulty-app: exec format error', exit 255)"
