# chaos-lab developer entry points. `make help` lists targets.

SHELL        := bash
IMAGE        ?= faulty-app
TAG          ?= 0.1.0
REGISTRY     ?=
PLATFORMS    ?= linux/amd64,linux/arm64
CLUSTER_NAME ?= chaos-lab
CHAOSCTL     := cargo run -q -p chaosctl --

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show this help
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z0-9_-]+:.*##/ {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

## ---- Rust -------------------------------------------------------------------

.PHONY: build
build: ## Build all crates (release)
	cargo build --release --workspace

.PHONY: check
check: fmt-check lint test validate ## Everything CI runs

.PHONY: fmt
fmt: ## Format the code
	cargo fmt --all

.PHONY: fmt-check
fmt-check:
	cargo fmt --all -- --check

.PHONY: lint
lint: ## Clippy with warnings as errors
	cargo clippy --workspace --all-targets -- -D warnings

.PHONY: test
test: ## Run all tests (no cluster, no cloud)
	cargo test --workspace

.PHONY: validate
validate: ## Lint the scenario catalog
	$(CHAOSCTL) validate

## ---- Images -----------------------------------------------------------------

.PHONY: image
image: ## Build faulty-app for the local architecture (loads into docker)
	docker buildx build --load -t $(IMAGE):$(TAG) .

.PHONY: image-amd64
image-amd64: ## Build an amd64-only faulty-app (for crashloop-startup/exec-format-error)
	docker buildx build --load --platform linux/amd64 -t $(IMAGE):$(TAG)-amd64 .

.PHONY: push
push: ## Push multi-arch $(TAG) and amd64-only $(TAG)-amd64 to REGISTRY (e.g. an ECR repo URL)
	@test -n "$(REGISTRY)" || { echo "set REGISTRY=<registry>/faulty-app"; exit 1; }
	docker buildx build --push --platform $(PLATFORMS) -t $(REGISTRY):$(TAG) .
	docker buildx build --push --platform linux/amd64 -t $(REGISTRY):$(TAG)-amd64 .

## ---- Local lab (k3d) --------------------------------------------------------

.PHONY: lab-up
lab-up: ## Create the k3d cluster + kube-prometheus-stack + Loki + Alloy
	CLUSTER_NAME=$(CLUSTER_NAME) ./lab/local/lab-up.sh

.PHONY: lab-down
lab-down: ## Delete the k3d cluster
	CLUSTER_NAME=$(CLUSTER_NAME) ./lab/local/lab-down.sh

.PHONY: lab-load
lab-load: image ## Build faulty-app and import it into the k3d cluster
	CLUSTER_NAME=$(CLUSTER_NAME) IMAGE=$(IMAGE):$(TAG) ./lab/local/lab-load-image.sh

.PHONY: lab-load-exec-format
lab-load-exec-format: ## Build + import faulty-app:$(TAG)-amd64-k3d (exec-format-error on k3d; see its README)
	@docker image inspect $(IMAGE):$(TAG) >/dev/null 2>&1 || $(MAKE) image
	@docker image inspect $(IMAGE):$(TAG)-amd64 >/dev/null 2>&1 || $(MAKE) image-amd64
	IMAGE=$(IMAGE) TAG=$(TAG) ./lab/local/build-exec-format-image.sh
	CLUSTER_NAME=$(CLUSTER_NAME) IMAGE=$(IMAGE):$(TAG)-amd64-k3d ./lab/local/lab-load-image.sh

.PHONY: live-regression
live-regression: ## Run every locally reproducible variant, snapshot, diagnose, print a scorecard
	cargo build -q --release -p chaosctl
	CONTEXT=k3d-$(CLUSTER_NAME) ./scripts/live-regression.sh

## ---- Scenarios --------------------------------------------------------------
# Usage: make inject SCENARIO=pod-oomkilled VARIANT=memory-leak

.PHONY: inject
inject: ## Inject SCENARIO/VARIANT into the local lab
	$(CHAOSCTL) inject $(SCENARIO) --variant $(VARIANT) --context k3d-$(CLUSTER_NAME)

.PHONY: reset
reset: ## Remove everything SCENARIO created
	$(CHAOSCTL) reset $(SCENARIO) --context k3d-$(CLUSTER_NAME)

.PHONY: snapshot
snapshot: ## Capture the chaos-lab namespace into snapshots/SCENARIO-VARIANT
	$(CHAOSCTL) snapshot --context k3d-$(CLUSTER_NAME) --prometheus-url http://localhost:9090 \
		--out snapshots/$(SCENARIO)-$(VARIANT) --scenario $(SCENARIO) --variant $(VARIANT)

## ---- AWS lab (Terraform; never run by tests) --------------------------------

.PHONY: tf-validate
tf-validate: ## terraform fmt -check + validate (no AWS calls)
	terraform -chdir=lab/aws fmt -check -recursive
	terraform -chdir=lab/aws init -backend=false -input=false >/dev/null
	terraform -chdir=lab/aws validate
