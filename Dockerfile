# syntax=docker/dockerfile:1.7
# Multi-arch image for faulty-app (linux/amd64 + linux/arm64 for Graviton).
# Cross-compiles on the build host's native arch, so no QEMU emulation is needed:
#   docker buildx build --platform linux/amd64,linux/arm64 -t faulty-app:0.1.0 .

ARG RUST_VERSION=1.100
FROM --platform=$BUILDPLATFORM rust:${RUST_VERSION}-slim-bookworm AS builder
ARG TARGETARCH
ARG BUILDARCH
WORKDIR /src

# Pick the Rust target and, when crossing architectures, a cross linker.
RUN set -eux; \
    case "$TARGETARCH" in \
      amd64) target=x86_64-unknown-linux-gnu;  gcc=gcc-x86-64-linux-gnu;  linker=x86_64-linux-gnu-gcc ;; \
      arm64) target=aarch64-unknown-linux-gnu; gcc=gcc-aarch64-linux-gnu; linker=aarch64-linux-gnu-gcc ;; \
      *) echo "unsupported TARGETARCH=$TARGETARCH" >&2; exit 1 ;; \
    esac; \
    if [ "$TARGETARCH" != "$BUILDARCH" ]; then \
      apt-get update && apt-get install -y --no-install-recommends "$gcc" libc6-dev-"$TARGETARCH"-cross \
      && rm -rf /var/lib/apt/lists/*; \
      echo "$linker" > /linker; \
    else \
      echo "cc" > /linker; \
    fi; \
    rustup target add "$target"; \
    echo "$target" > /target

COPY Cargo.toml Cargo.lock ./
COPY crates ./crates

RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,target=/src/target,id=faulty-app-target-${TARGETARCH} \
    set -eux; \
    target="$(cat /target)"; \
    linker_var="CARGO_TARGET_$(echo "$target" | tr 'a-z-' 'A-Z_')_LINKER"; \
    export "$linker_var=$(cat /linker)"; \
    cargo build --release --locked -p faulty-app --target "$target"; \
    cp "target/$target/release/faulty-app" /faulty-app

# distroless/cc: glibc + libgcc, no shell, no package manager (~25 MB total).
FROM gcr.io/distroless/cc-debian12:nonroot
LABEL org.opencontainers.image.title="faulty-app" \
      org.opencontainers.image.description="Deliberately misbehaving HTTP service for chaos-lab scenarios" \
      org.opencontainers.image.licenses="MIT"
COPY --from=builder /faulty-app /usr/local/bin/faulty-app
USER 65532:65532
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/faulty-app"]
CMD ["serve"]
