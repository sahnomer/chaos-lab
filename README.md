# chaos-lab

**Reproduce production incidents on demand, then turn them back into offline test fixtures.**

Diagnosis tools (Kubernetes troubleshooters, incident agents, evaluation harnesses) can be
built and scored against the [scenario catalog](scenarios/SCHEMA.md) that lives in this
repository, where **one symptom has many root causes**.
chaos-lab makes those scenarios real:

* **`faulty-app`**: one small Rust (axum) service whose misbehaviour is chosen by env vars,
  so a single image reproduces a memory leak, a too-small limit, a traffic spike, a slow
  dependency, a crash on a missing secret, log floods, and more.
* **`chaosctl`**: lists, lints, **injects** and **resets** scenario variants on a cluster
  (kube-rs, server-side apply, ordered multi-step plans, reversible node preparation),
  **snapshots** a live namespace into the catalog's fixture format (`k8s.json`,
  `logs.jsonl`, `metrics.json`), and **runs** inject, wait, snapshot and reset as one
  scriptable step for live regression tests.
* **Labs**: a free local k3d lab (Prometheus, Grafana, Loki, Alloy) and a cheap,
  disposable **EKS on Graviton spot** lab in Terraform.

```
$ chaosctl list
SCENARIO                       SEVERITY  VARIANTS  TITLE
kubernetes/crashloop-startup   high             4  Pod stuck in CrashLoopBackOff right after a deploy
kubernetes/pod-oomkilled       high             4  Pod repeatedly OOMKilled
kubernetes/pods-pending        high             4  Pods stuck in Pending
```

## Architecture

```mermaid
flowchart LR
    subgraph catalog["scenarios/ (shared catalog)"]
        yaml["scenario.yaml<br/>variants + evidence"]
        inject["inject/&lt;variant&gt;/*.yaml"]
        fixtures["fixtures/&lt;variant&gt;/<br/>k8s.json · logs.jsonl · metrics.json<br/>expected.json"]
    end

    subgraph chaosctl["chaosctl (Rust CLI)"]
        lint["validate<br/>(pluggable Rule trait)"]
        apply["inject / reset<br/>(server-side apply)"]
        snap["snapshot<br/>(ClusterSource + MetricsSource traits)"]
    end

    subgraph cluster["k3d (local) or EKS Graviton spot (AWS)"]
        app["faulty-app pods<br/>env-selected faults"]
        prom["Prometheus<br/>(kube-prometheus-stack)"]
        loki["Loki + Alloy"]
        api["kube-apiserver<br/>objects · Events · logs"]
    end

    yaml --> lint
    fixtures --> lint
    inject --> apply --> api --> app
    app -- "/metrics (PodMonitor)" --> prom
    app -- "JSON logs" --> loki
    api --> snap
    prom --> snap
    snap -- "new fixture" --> fixtures
    fixtures -. "offline, in CI" .-> tools["diagnosis tools · evals"]
```

The loop: **inject** a variant, watch the symptom appear, **snapshot** the evidence, write
`expected.json`, and commit. From then on every tool can be tested against that incident
offline, in CI, at zero cloud cost.

### Workspace layout

```
chaos-lab/
├── crates/
│   ├── chaos-catalog/   # library: catalog model, fixture formats, loader, linter (reusable by other tools)
│   ├── chaosctl/        # CLI: list/show/validate/inject/reset/snapshot
│   └── faulty-app/      # the misbehaving service + built-in load generator
├── lab/
│   ├── local/           # k3d config, pinned helm values, lab-up/down scripts, PodMonitor
│   └── aws/             # Terraform: VPC, EKS (Graviton spot), ECR, Budgets
├── Dockerfile           # multi-arch (amd64/arm64) cross-compiled, distroless, non-root
└── Makefile
```

### Design choices

| Decision | Why |
|---|---|
| **One app, many faults** (`FAULTY_*` env vars + `PATCH /admin/config`) | A new variant is a new manifest, not new code. Faults can also be flipped live during a demo. |
| **Data-driven inject** (`inject/<variant>/*.yaml` in the catalog) | Scenario authors add variants without touching Rust. chaosctl adds namespace, labels (`chaos-lab.dev/scenario`, `/variant`) and image overrides. |
| **Optional `plan.yaml` per variant** | Ordered steps (a healthy release, *then* the bad rollout), node preparation that reset reverts, per-lab variables, and the "symptom is visible" condition for `chaosctl run`. Still data, still no Rust per variant. |
| **Realistic timings by default, `--speed` for demos** | The first live run showed that a 3-minute leak looks like a startup working set. Manifests now carry realistic rates; `--speed` compresses only the documented time-driven knobs. |
| **Server-side apply** with field manager `chaosctl` | Idempotent. Applying variant B over variant A removes fields only A set. |
| **Linter as a `Rule` trait** | New invariants are one `impl Rule`. Rules cover ids, categories, ≥2 variants, distinct root causes, fixture formats, orphan dirs, live-inject paths, and leaked AWS account ids / access keys. |
| **Snapshot behind traits** (`ClusterSource`, `MetricsSource`) | The whole capture pipeline is unit-tested with in-memory fakes. Its output is checked against the same format validators the catalog linter uses. |
| **Never captures secret values** | Secrets are kept as evidence (name, type, owner, key names: "the Secret is `orders-api-secrets`, not `orders-api-secret`") but every value becomes `REDACTED` and `stringData`/annotations are dropped. `managedFields` keep *who changed what, when* but lose the field trees. Bulky node image lists are dropped. |
| **Two Prometheus transports** | `--prometheus-url` (the lab's `localhost:9090`) or the API-server service proxy (`--prometheus-service ns/svc:port`, the default), which needs no port-forward and works on EKS. |
| **No AWS calls anywhere in code or tests** | AWS is only touched by `terraform apply`, which you run yourself. |

## Quickstart

Prerequisites: Rust ≥ 1.95. For the live lab you also need Docker, k3d, kubectl and helm.

```bash
# 1. Build, test, lint the catalog (no cluster, no cloud)
make check                       # fmt + clippy -D warnings + tests + chaosctl validate

# 2. Explore the catalog
cargo run -p chaosctl -- list
cargo run -p chaosctl -- show pod-oomkilled
cargo run -p chaosctl -- inject pod-oomkilled --variant traffic-spike --dry-run   # render only

# 3. Local lab (free): k3d + kube-prometheus-stack + Loki + Alloy
make lab-up                      # Grafana http://localhost:3000 (admin / chaos-lab), Prometheus :9090
make lab-load                    # build faulty-app:0.1.0 and import it into k3d

# 4. Reproduce, observe, capture, clean up
make inject   SCENARIO=pod-oomkilled VARIANT=memory-leak
kubectl -n chaos-lab get pods,events -w                       # watch OOMKilled restarts appear
make snapshot SCENARIO=pod-oomkilled VARIANT=memory-leak      # -> snapshots/pod-oomkilled-memory-leak/
make reset    SCENARIO=pod-oomkilled

# ...or all of it in one scriptable step (exit 0 = symptom seen, 2 = timed out)
cargo run -p chaosctl -- run pod-oomkilled -v memory-leak -n cl-leak --speed demo \
    --snapshot-out snapshots/memory-leak --reset --delete-namespace

# 5. Live regression: every locally reproducible variant, diagnosed by your diagnoser, scored
make lab-load-exec-format        # once: the k3d stand-in image for exec-format-error
DIAGNOSER='my-tool diagnose -f {snapshot} -o json' PARALLEL=4 make live-regression
make lab-down
```

`chaosctl snapshot` writes `k8s.json`, `logs.jsonl` and `metrics.json`. With
`--scenario/--variant` it also writes an `expected.json` skeleton, which you then fill in.
After that, move the directory to `scenarios/<category>/<id>/fixtures/<variant>/` and
run `chaosctl validate`.

### AWS lab (costs money)

See [`lab/aws/README.md`](lab/aws/README.md). It runs a small EKS cluster on **Graviton
spot** nodes, for the variants that only exist on AWS (VPC CNI IP exhaustion, arm64
exec-format errors, EBS zone affinity).

| `network_mode` | What you get | ≈ cost |
|---|---|---|
| `single-nat` (default) | private nodes, one NAT gateway | **~$0.18/h** (~$130/month if forgotten) |
| `public-nodes` | nodes in public subnets, no NAT | **~$0.14/h** (~$100/month if forgotten) |

> [!CAUTION]
> **Run `terraform -chdir=lab/aws destroy` as soon as you are done.** Delete
> LoadBalancer Services and PVCs created from Kubernetes *first*, because Terraform does
> not know about them. An AWS Budgets alarm (default $20/month) emails you, but budgets
> **never stop spending**.

## faulty-app

```
faulty-app [serve]     # HTTP service (default)
faulty-app loadgen     # open-loop load generator (for traffic-driven variants)
```

| Route | Purpose |
|---|---|
| `GET\|POST /work` | Business endpoint. Latency, errors, memory, dependency and log faults apply here. |
| `GET /healthz` / `GET /readyz` | Liveness (process up) / readiness (startup finished) |
| `GET /metrics` | OpenMetrics: `http_requests_total`, `http_request_duration_seconds`, `faulty_cache_bytes`, `faulty_inflight_request_bytes`, `faulty_dependency_requests_total`, `process_resident_memory_bytes`, ... |
| `GET\|PATCH /admin/config` | Inspect or change runtime faults live (JSON partial update; `null` clears optional fields) |
| `POST /admin/cache/clear` | Drop the leaking cache |

Logs are structured JSON, one object per line, ready for Loki.

**Startup faults** (fixed at boot; the port is bound only after these finish):

| Env var | Effect | Typical variant |
|---|---|---|
| `FAULTY_REQUIRED_ENV` / `FAULTY_REQUIRED_FILES` | exit 1 if any are missing | crashloop-startup/missing-secret-env |
| `FAULTY_STARTUP_DEPENDENCY` + `FAULTY_STARTUP_DEPENDENCY_CONNECT_SECS` | slow "DB connect" with retry logs; SIGTERM during startup exits 143 | crashloop-startup/slow-dependency-liveness-kill |
| `FAULTY_STARTUP_DELAY_SECS` | slow warm-up, port closed | slow starts |
| `FAULTY_BASELINE_MEMORY_MB` | fixed working set allocated and touched at startup | pod-oomkilled/limit-too-low |

**Runtime faults** (env sets the initial value; `PATCH /admin/config` changes them live):

| Env var | Effect | Typical variant |
|---|---|---|
| `FAULTY_LEAK_BYTES_PER_SEC` / `_PER_REQUEST`, `FAULTY_CACHE_NAME` | unbounded cache growth over time or with traffic | pod-oomkilled/memory-leak, sidecar-bloat |
| `FAULTY_REQUEST_MEMORY_FACTOR`, `FAULTY_REQUEST_HOLD_MS` | per-request buffer = payload × factor | pod-oomkilled/traffic-spike |
| `FAULTY_ERROR_RATE` | fraction of 500s | 5xx scenarios |
| `FAULTY_LATENCY_MS`, `FAULTY_LATENCY_JITTER_MS` | added latency | latency SLO burn |
| `FAULTY_DEPENDENCY_URL` or `FAULTY_DEPENDENCY_LATENCY_MS` / `_FAILURE_RATE` / `_TIMEOUT_MS` | real or simulated downstream; 502/504 on failure | dependency outages |
| `FAULTY_LOG_MODE=debug-spam\|stacktrace`, `FAULTY_LOG_SPAM_LINES_PER_SEC` | debug flood (log level reloads at runtime) or a stack trace per request | log-cost scenarios |
| `FAULTY_CRASH_AFTER_SECS` | exit 1 after N seconds | crash loops |

Loadgen: `FAULTY_LOADGEN_TARGET`, `_RPS`, `_PAYLOAD_BYTES`, `_CONCURRENCY`, `_DURATION_SECS`.
Every variable also exists as a flag (`faulty-app serve --help`).

The image is multi-arch (amd64 and arm64). It is cross-compiled on the build host, with no
QEMU, and runs as non-root on `distroless/cc`. `make image-amd64` builds a deliberately
single-arch tag for the exec-format-error variant on EKS; `make lab-load-exec-format` builds
the local k3d stand-in (see [Validation notes](#validation-notes-first-live-run)).

## chaosctl

| Command | What it does |
|---|---|
| `list [--category c] [--tag t] [-o json]` | Catalog overview |
| `show <scenario> [-o json]` | Symptoms, variants, distinguishing evidence, fixtures present, live-inject availability |
| `validate [--strict] [--list-rules]` | Lints the catalog. Exits non-zero on errors (`--strict`: also on warnings). Runs in `cargo test` against the real catalog. |
| `inject <scenario> -v <variant> [-n ns] [--context c] [--lab auto\|local\|eks] [--speed s] [--image repo] [--force] [--dry-run]` | Server-side applies `inject/<variant>/`, following its `plan.yaml` (node prep, ordered steps, waits, pauses). `--image <ECR repo>` swaps the repository and keeps each manifest's tag. Refuses `eks-only` variants on a local lab unless `--force`. |
| `run <scenario> -v <variant> [inject options] [--wait-for COND]... [--timeout d] [--snapshot-out dir] [--reset [--delete-namespace]] [--summary-json f]` | Inject, wait until every condition holds (default: the plan's `run.waitFor`), snapshot (window = whole run), optionally reset, even after a timeout or an error. Exit 0 = met, 2 = timed out. The snapshot dir gets the catalog's `expected.json`. |
| `reset <scenario> [-n ns] [--delete-namespace] [--dry-run]` | Deletes every object that *any* variant of the scenario creates (404s are fine) and restores nodes prepared for that namespace |
| `snapshot -n ns -o dir [--since 30m] [--prometheus-url u \| --prometheus-service ns/svc:port \| --no-metrics] [--query name=promql]... [--scenario s --variant v]` | Captures objects, Events, current and previous container logs, and Prometheus range queries |

`--wait-for` conditions (all must hold at the same time; evaluated in the target namespace):

| Condition | Holds when |
|---|---|
| `available` | every Deployment / StatefulSet is rolled out with all replicas available |
| `restarts>=N` | some container has restarted at least N times |
| `reason=X` | some container is waiting / terminated / last terminated with reason X (`OOMKilled`, `CrashLoopBackOff`, `StartError`, ...) |
| `event=X` / `event=X~text` | an Event with reason X exists (whose message contains `text`) |
| `pending>=DUR` | some pod has been Pending for at least DUR |
| `elapsed>=DUR` | DUR has passed since the wait started |

Scenarios can be named by `id` or `category/id`. The catalog is found by walking up from the
current directory to a `scenarios/SCHEMA.md`, or set with `--catalog` / `CHAOS_CATALOG`.

### Inject plans (`inject/<variant>/plan.yaml`)

Without a plan, a variant applies every manifest in its directory at once. A plan adds what one
apply cannot express (format and lint rules: `chaos-catalog/src/plan.rs`, rule `inject-plan`):

```yaml
vars:                          # ${NAME} in manifests; ${NAMESPACE} is built in
  ZONE: {local: eu-west-1a, eks: eu-west-1c}
nodePrep:                      # applied before the manifests, reverted by reset
  - nodes: one-worker          # one-worker | all
    labs: [local]              # optional, default: every lab
    labels: {workload: gpu}
    taints: [{key: nvidia.com/gpu, value: "true", effect: NoSchedule}]   # NoExecute is rejected
steps:                         # ordered; default: one step applying every file
  - apply: 01-healthy.yaml
    waitFor: [available]
    timeout: 5m                # divided by --speed, floor 2m
    pause: 10m                 # realistic; divided by --speed, floor 30s
  - apply: 02-limit-lowered.yaml
run:                           # defaults for `chaosctl run`
  waitFor: ["reason=OOMKilled", "restarts>=2"]
  timeout: 10m                 # divided by --speed, floor 3m
```

* **Node preparation is reversible and scoped.** chaosctl records exactly what it changed
  (previous label values, the taints it added) in the node annotation
  `prep.chaos-lab.dev/<namespace>` and `reset` restores that, nothing else. Pre-existing labels
  get their old value back; pre-existing taints are never removed. Another variant preparing
  the same node for the same namespace is refused.
* **Cluster-scoped objects carry the namespace** (`pvc-data-postgres-0-${NAMESPACE}`), so runs
  in different namespaces never share, or delete, each other's PersistentVolume.
* **`--lab auto`** picks `local` for `k3d-`/`kind-`/`minikube`/`docker-desktop`/`orbstack`/`colima`/
  `rancher-desktop` contexts and `eks` otherwise; it selects `vars` and `nodePrep` entries.

### Speed: realistic by default

Manifests carry **realistic** rates (a leak takes tens of minutes to OOM, like the fixtures).
`--speed realistic|demo|fast|<factor>` (1x, 4x, 10x) compresses time by this convention:

| Scaled by `--speed` | How |
|---|---|
| `FAULTY_*_BYTES_PER_SEC`, `FAULTY_*_BYTES_PER_REQUEST` env vars | multiplied |
| `FAULTY_*_AFTER_SECS` env vars | divided (at least 1) |
| plan `pause`, step `timeout`, `run.timeout` | divided (floors 30s / 2m / 3m) |

Nothing else changes: request rates, payload sizes, limits, probe timings, startup delays
and node layout define *which* failure happens, so they keep their real values. Workloads
injected at a speed other than 1x carry the annotation `chaos-lab.dev/speed`, so a snapshot
records that time was compressed.

Time to symptom per variant (from the manifest comments; live numbers in the validation notes):

| Variant | realistic (1x) | demo (4x) | fast (10x) |
|---|---|---|---|
| memory-leak (128 KiB/s into 256Mi) | first OOM ~26 min | ~7 min | ~2.6 min, looks like a startup working set: avoid for diagnoser tests |
| sidecar-bloat (128 KiB/s into the 64Mi sidecar) | ~7 min | ~2 min | ~45 s |
| limit-too-low | 10 min healthy at 512Mi, then OOM seconds after the 128Mi rollout | 2.5 min, then seconds | 1 min, then seconds |
| traffic-spike | 10 min at 60 rps (120-145Mi of 256Mi, measured), OOM ~20 s after traffic triples to 180 rps | 2.5 min, then seconds | 1 min, then seconds |
| crashloop-startup/* | 2 restarts in 30 s to 2 min (probe and backoff timings, not scaled) | same | same |
| pods-pending/* | FailedScheduling immediately; runs wait for 1 min of Pending | same | same |

### Live regression (`scripts/live-regression.sh`)

Runs every locally reproducible variant through `chaosctl run ... --reset --delete-namespace`,
each in its own numbered namespace (`cl-1`, `cl-2`, ...), runs a diagnoser on each snapshot, and compares the
top root cause with the catalog's `expected.json`:

```bash
export DIAGNOSER='my-tool diagnose -f {snapshot} -o json'
PARALLEL=4 SPEED=demo scripts/live-regression.sh
ONLY=pods-pending,pod-oomkilled/memory-leak scripts/live-regression.sh
DIAGNOSER='my-tool --fixture {snapshot} --json' DIAG_JQ='.top.category' scripts/live-regression.sh
```

`DIAGNOSER` is required (any command; `{snapshot}` is replaced by the snapshot directory).
Defaults: `CONTEXT=k3d-chaos-lab`, `SPEED=demo`, `PARALLEL=1`, `DIAG_JQ='.findings[0].root_cause'`,
and exact slug matching unless `ALIASES_CMD` prints the diagnoser's alias table. It
skips `eks-only` variants, resets everything on Ctrl-C, writes
`live-regression/<ts>/<scenario>/<variant>/{run.log,run.json,snapshot/,diagnosis.json}` plus
`scorecard.tsv`, and exits 1 unless every variant passed. `RESCORE=1 OUT=<dir>` re-runs only
the diagnoser on an earlier run's snapshots (no cluster access), for when the diagnoser changed.

## Validation notes (first live run)

The first live run (k3d, Kubernetes 1.36, arm64 Docker Desktop, 2026-12-11) found these
problems; status after the fixes:

| Finding | Fix |
|---|---|
| Grafana OOMKilled in the lab; port 8080 clashed | Grafana limits raised; faulty-app host port moved to 18080 |
| memory-leak leaked 1 MiB/s, OOM after ~3 min: indistinguishable from a startup working set | 128 KiB/s (~26 min to OOM, same order as the fixture); `--speed` for demos; same review for sidecar-bloat |
| limit-too-low had no rollout history (the bad limit was the first and only release) | two-step plan: healthy 512Mi release, pause, then the 128Mi upgrade; the old pod keeps serving while the new ReplicaSet crash-loops, like the fixture |
| traffic-spike started at full load, no baseline | three-step plan: the service, then 60 rps of normal traffic (120-145Mi of 256Mi measured; per-request factor lowered from 160 to 96 because 160 already sat at ~233Mi), then the campaign triples it to 180 rps. The loadgen must start only after the app is available: started together, its 128 connections piled up on the not-ready Service and hit the first ready pod at once (a thundering herd that OOMKilled it before any baseline existed; seen in the first regression run) |
| Snapshots dropped Secrets entirely, so `missing-secret-env` lost its key evidence (the similarly named Secret that does exist) | Secrets are captured with every value replaced by `REDACTED` |
| taint-selector-mismatch produced a plain selector mismatch (no node had the label or taint) | `nodePrep` labels and taints one worker; reset reverts it. Live message: `1 node(s) didn't match Pod's node affinity/selector, 1 node(s) had untolerated taint(s)`. Kubernetes 1.36 no longer prints the taint key the fixture shows |
| exec-format-error: amd64 image imported into arm64 k3d gave `ErrImagePull`, not exec format error | see below |
| pvc-az-mismatch worked but did not match the fixture's story, and its fixed-name PV would collide across namespaces | StatefulSet + gp3-style EBS CSI PV pinned via `topology.ebs.csi.aws.com/zone`, nodes labelled into another zone (local), PV name per namespace. Live message on 1.36: `didn't match PersistentVolume's node affinity` (the fixture's older wording is `volume node affinity conflict`) |

**Live regression results** (k3d-chaos-lab, `SPEED=demo PARALLEL=4`, diagnoser = a separate
Kubernetes diagnosis tool built 2026-12-11T10:36Z while it was still being changed; `live-regression/run2`, plus
`run3` for traffic-spike after its baseline fix):

| Variant | Symptom (s after last step) | Diagnosed top root cause | Result |
|---|---|---|---|
| crashloop-startup/missing-secret-env | 15 | missing-secret-or-config | PASS (FAIL in run1, before Secrets were captured) |
| crashloop-startup/slow-dependency-liveness-kill | 65 | liveness-probe-too-aggressive | PASS |
| crashloop-startup/exec-format-error | 15 | image-architecture-mismatch | PASS |
| crashloop-startup/bad-command | 15 | invalid-container-command | PASS |
| pod-oomkilled/memory-leak | 412 (first OOM, 4x) | application-memory-leak | PASS |
| pod-oomkilled/limit-too-low | 15 | memory-limit-too-low | PASS |
| pod-oomkilled/traffic-spike | 20 | memory-limit-too-low (0.55) | **FAIL**: the diagnoser sees the restarted container OOM "1s after start" and misses the request-rate step |
| pod-oomkilled/sidecar-bloat | 131 | sidecar-memory-bloat | PASS |
| pods-pending/insufficient-cpu | 62 | insufficient-node-resources | PASS |
| pods-pending/taint-selector-mismatch | 61 | untolerated-taint | PASS |
| pods-pending/pvc-az-mismatch | 61 | volume-zone-mismatch | PASS |

10/11. Catalog slugs are compared through the diagnoser's alias table (e.g. `pv-zone-affinity-conflict`
is its `volume-zone-mismatch`). The traffic-spike PASS in run1/run2 is not counted: that
inject was broken (pods were OOMKilled at baseline).

**exec-format-error on k3d.** A genuine amd64 image cannot fail locally on Docker Desktop:
importing it into arm64 nodes leaves it unusable (the kubelet falls back to Docker Hub), and if
pulled from a registry it *runs*, because Docker Desktop registers Rosetta/QEMU `binfmt_misc`
handlers for x86-64. `make lab-load-exec-format` therefore builds `faulty-app:0.1.0-amd64-k3d`:
the real amd64 binary with only its ELF `e_machine` field changed to an architecture nothing
emulates, in an arm64-labelled image. The kernel refuses it with `ENOEXEC` and the pod shows the
same evidence as EKS (`exec /usr/local/bin/faulty-app: exec format error`, exit 255,
CrashLoopBackOff on an arm64 node). The plan selects that tag on `--lab local` and the genuine
`faulty-app:0.1.0-amd64` on EKS.

**EKS-only variants** (`live_inject: eks-only` in `scenario.yaml`; chaosctl refuses them on a local
lab without `--force`, the regression script skips them):

| Variant | Why not local |
|---|---|
| pods-pending/vpc-cni-ip-exhaustion | needs the AWS VPC CNI. k3d's flannel + host-local IPAM fails differently (`no IP addresses available in range set`) and k3s caps nodes at 110 pods, so the scheduler stops first |

## Scenarios covered

The catalog content is owned by this project (fixtures, ground truth and live-inject manifests):

| Scenario | Variant | Root cause (`root_cause_category`) | Live inject |
|---|---|---|---|
| **pod-oomkilled** | memory-leak | `application-memory-leak` | k3d / EKS |
| | limit-too-low | `memory-limit-below-working-set` | k3d / EKS |
| | traffic-spike | `traffic-spike-per-request-memory` (HPA on CPU only) | k3d / EKS |
| | sidecar-bloat | `sidecar-unbounded-buffer` | k3d / EKS |
| **crashloop-startup** | missing-secret-env | `missing-secret-env-var` (optional `envFrom` to a misnamed Secret) | k3d / EKS |
| | slow-dependency-liveness-kill | `liveness-probe-kills-slow-startup` | k3d / EKS |
| | exec-format-error | `image-architecture-mismatch` (amd64 image on Graviton) | EKS / k3d (emulation-proof stand-in image) |
| | bad-command | `invalid-container-command` (`StartError`, exit 128) | k3d / EKS |
| **pods-pending** | insufficient-cpu | `insufficient-cpu-capacity` | k3d / EKS |
| | vpc-cni-ip-exhaustion | `vpc-cni-subnet-ip-exhaustion` (scheduled, but `FailedCreatePodSandBox`) | **EKS only** (`eks-only`) |
| | taint-selector-mismatch | `missing-toleration-for-node-taint` | k3d / EKS (node prep) |
| | pvc-az-mismatch | `pv-zone-affinity-conflict` (EBS volume in another AZ) | k3d (node prep) / EKS |

Each variant ships evidence in real Kubernetes, Event, kubelet and AWS API shapes. It
includes at least one deliberate **red herring** (a recent unrelated ConfigMap edit, a noisy
but harmless warning, etc.), listed in `expected.json` so evals can penalise tools that
blame it.

## Testing

```bash
cargo test --workspace     # 71 tests, no cluster or cloud needed
```

* **chaos-catalog**: model parsing, fixture format checks, inject plans (parsing, conditions,
  `${VAR}` substitution, directory checks), every lint rule against synthetic bad catalogs,
  plus the real catalog with zero errors.
* **faulty-app**: config parsing and patch validation, startup checks, every fault through
  the router (`tower::oneshot`), a real downstream call against a second instance, and
  loadgen against a live server.
* **chaosctl**: manifest preparation (namespaces, labels, image override, apply order,
  `--speed` env scaling), node prep planning (pick, apply, exact revert), wait-condition
  evaluation against recorded Pod/Event/Deployment state,
  kubelet log parsing, Prometheus matrix parsing, and snapshot collection with fakes.
  Snapshot output must pass the catalog format checks. End-to-end binary tests cover
  `validate`, `list`, `show`, and `inject`/`reset --dry-run` for every inject directory in
  the catalog.

## Roadmap

What is **done** vs **stubbed / not yet built**:

- [x] faulty-app with 12 fault knobs, live reconfiguration, metrics, JSON logs, loadgen
- [x] chaosctl list/show/validate/inject/reset/snapshot
- [x] 12 variants across 3 scenarios with fixtures, ground truth and inject manifests
- [x] Local lab (pinned charts) and AWS lab (`terraform validate` clean)
- [x] `chaosctl run` (inject, wait for conditions, snapshot, reset) and
  `scripts/live-regression.sh`; run by hand against the k3d lab (see validation notes).
- [ ] **No k3d job in CI yet.** The kube-rs adapters (`kube_ops`, `nodeprep`, `wait`,
  `snapshot::cluster`) are exercised by hand with the live regression script, and in CI only
  through traits, pure planners and dry-runs. Next: a CI job running `live-regression.sh`.
- [x] Snapshots no longer name the injected scenario: chaosctl's `scenario` / `variant` labels and
  node-preparation annotations are stripped, and the regression script numbers its namespaces.
- [ ] The `FAULTY_*` environment variables are still visible in captured pod specs, and some of them
  describe the fault (`FAULTY_LEAK_BYTES_PER_SEC`). Move them behind a neutral config source
  before using live captures as blind fixtures.
- [ ] Snapshot from **Loki** (logs of pods that were already deleted), and an **Amazon
  Managed Prometheus** `MetricsSource` (SigV4).
- [ ] AWS evidence capture (`aws.json`, `cloudtrail.jsonl`) behind an `AwsSource` trait,
  tested with recorded fixtures. Today those files are hand-written.
- [ ] `vpc-cni-ip-exhaustion` needs EKS with a deliberately tiny subnet or `maxPods` override.
  A Terraform toggle for that is not wired yet (see `inject/.../README.md`).
- [x] The image builds locally (Docker Desktop, arm64) and runs in the k3d lab; CI builds it
  for both architectures.

## License

[MIT](LICENSE)
