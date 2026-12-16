#!/usr/bin/env bash
# Live regression: reproduce every locally reproducible scenario variant on a real cluster,
# snapshot it, run a diagnoser on the snapshot, and score the diagnosis against the
# catalog's expected.json.
#
#   scripts/live-regression.sh                       # everything, sequentially, --speed demo
#   PARALLEL=4 scripts/live-regression.sh            # 4 variants at a time
#   ONLY=pod-oomkilled/memory-leak,pods-pending scripts/live-regression.sh
#
# Each variant runs in its own numbered namespace (${NS_PREFIX}1, ${NS_PREFIX}2, ...), because a
# namespace named after the variant would give the diagnoser the answer. It goes through
# `chaosctl run ... --reset --delete-namespace`, so nothing is left behind (node prep included).
# Variants marked `live_inject: eks-only` are skipped.
#
# Configuration (environment variables):
#   CONTEXT     kube context                      (default: k3d-chaos-lab)
#   SPEED       chaosctl --speed                  (default: demo; realistic|demo|fast|<factor>)
#   PARALLEL    variants run at the same time     (default: 1)
#   ONLY        comma list of scenario or scenario/variant filters (default: all)
#   OUT         output directory                  (default: live-regression/<timestamp>)
#   NS_PREFIX   namespace prefix                  (default: cl-)
#   CHAOSCTL    chaosctl binary                   (default: target/release/chaosctl)
#   DIAGNOSER   diagnoser command, required; {snapshot} is replaced by the snapshot directory
#               (e.g. 'my-tool diagnose -f {snapshot} -o json')
#   DIAG_JQ     jq filter extracting the diagnosed root-cause slug from the diagnoser's stdout
#               (default: '.findings[0].root_cause // "none"')
#   ALIASES_CMD command printing [{"slug": ..., "aliases": [...]}] so catalog slugs can be
#               mapped to the diagnoser's own (default: empty, exact match only)
#   EXTRA_RUN_ARGS  extra arguments for every `chaosctl run` (e.g. "--prometheus-url http://localhost:9090")
#   LOAD_EXEC_FORMAT_IMAGE  build+import the exec-format-error image first (default: 1)
#   RESCORE=1   do not touch the cluster: re-run the diagnoser on the snapshots already in
#               $OUT and print a fresh scorecard (e.g. after the diagnoser changed)
#
# Exit status: 0 when every variant passed, 1 otherwise.
set -uo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
cd "$here" || exit 1

CONTEXT="${CONTEXT:-k3d-chaos-lab}"
SPEED="${SPEED:-demo}"
PARALLEL="${PARALLEL:-1}"
ONLY="${ONLY:-}"
OUT="${OUT:-live-regression/$(date -u +%Y%m%dT%H%M%SZ)}"
NS_PREFIX="${NS_PREFIX:-cl-}"
CHAOSCTL="${CHAOSCTL:-$here/target/release/chaosctl}"
# (Defaults live in their own variables: a literal "}" would end a ${VAR:-default}.)
default_jq='.findings[0].root_cause // "none"'
DIAGNOSER="${DIAGNOSER:-}"
DIAG_JQ="${DIAG_JQ:-$default_jq}"
EXTRA_RUN_ARGS="${EXTRA_RUN_ARGS:-}"
ALIASES_CMD="${ALIASES_CMD:-}"
LOAD_EXEC_FORMAT_IMAGE="${LOAD_EXEC_FORMAT_IMAGE:-1}"
RESCORE="${RESCORE:-0}"

die() { echo "error: $*" >&2; exit 2; }
command -v jq >/dev/null || die "jq is required"
[[ -n "$DIAGNOSER" ]] || die "set DIAGNOSER to a diagnoser command, e.g. 'my-tool diagnose -f {snapshot} -o json'"
[[ -x "$CHAOSCTL" ]] || die "chaosctl not found at $CHAOSCTL (cargo build --release -p chaosctl)"
[[ "$NS_PREFIX" == *- ]] || die "NS_PREFIX must end with '-'"

if [[ "$RESCORE" == 1 ]]; then
  [[ -d "$OUT" ]] || die "RESCORE=1 needs OUT=<existing output directory>"
fi
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
started_file="$OUT/.started"
: >"$started_file"

# ---- which variants -----------------------------------------------------------------------
selected() { # scenario variant
  [[ -z "$ONLY" ]] && return 0
  local f
  IFS=',' read -r -a filters <<<"$ONLY"
  for f in "${filters[@]}"; do
    [[ "$f" == "$1" || "$f" == "$1/$2" ]] && return 0
  done
  return 1
}

variants=()   # "scenario variant"
skipped=()
for scenario in $("$CHAOSCTL" list -o json | jq -r '.[].id'); do
  short="${scenario#*/}"
  while IFS=$'\t' read -r variant lab; do
    [[ -z "$variant" ]] && continue
    selected "$short" "$variant" || continue
    case "$lab" in
      local+eks) variants+=("$short $variant") ;;
      eks-only) skipped+=("$short/$variant (eks-only)") ;;
    esac
  done < <("$CHAOSCTL" show "$scenario" -o json | jq -r '.variants[] | [.variant.id, .live_inject_lab] | @tsv')
done
[[ ${#variants[@]} -gt 0 ]] || die "no variants selected"

echo "live regression: ${#variants[@]} variant(s), context $CONTEXT, speed $SPEED, parallel $PARALLEL"
echo "output: $OUT"
for s in ${skipped[@]+"${skipped[@]}"}; do echo "skip: $s"; done

if [[ "$RESCORE" != 1 && "$LOAD_EXEC_FORMAT_IMAGE" == 1 ]] && printf '%s\n' "${variants[@]}" | grep -q ' exec-format-error$'; then
  echo "==> preparing the exec-format-error image (make lab-load-exec-format)"
  make -s lab-load-exec-format CLUSTER_NAME="${CONTEXT#k3d-}" >"$OUT/lab-load-exec-format.log" 2>&1 \
    || echo "warning: lab-load-exec-format failed, see $OUT/lab-load-exec-format.log"
fi

# ---- cleanup on interrupt -----------------------------------------------------------------
cleanup() {
  echo
  echo "interrupted: resetting started variants" >&2
  jobs -p | xargs kill 2>/dev/null
  while read -r scenario ns; do
    [[ -n "$scenario" ]] && "$CHAOSCTL" reset "$scenario" -n "$ns" --context "$CONTEXT" --delete-namespace >/dev/null 2>&1
  done <"$started_file"
  exit 130
}
trap cleanup INT TERM

# ---- one variant --------------------------------------------------------------------------
diagnose() { # variant output dir
  local dir="$1"
  [[ -f "$dir/snapshot/k8s.json" ]] || return 0
  local cmd="${DIAGNOSER//\{snapshot\}/$dir/snapshot}"
  # The diagnoser's exit code is ignored (many diagnosers exit 1 when they find something).
  bash -c "$cmd" >"$dir/diagnosis.json" 2>"$dir/diagnosis.stderr"
}

run_one() { # scenario variant number
  local scenario="$1" variant="$2"
  local ns="${NS_PREFIX}$3"
  local dir="$OUT/$scenario/$variant"
  mkdir -p "$dir"
  echo "$scenario $ns" >>"$started_file"
  echo "$ns" >"$dir/namespace"
  local t0=$SECONDS
  # shellcheck disable=SC2086
  "$CHAOSCTL" run "$scenario" -v "$variant" -n "$ns" --context "$CONTEXT" --speed "$SPEED" \
    --snapshot-out "$dir/snapshot" --summary-json "$dir/run.json" --reset --delete-namespace \
    $EXTRA_RUN_ARGS >"$dir/run.log" 2>&1
  local rc=$?
  echo "$rc" >"$dir/run.rc"
  diagnose "$dir"
  printf '  done %-45s rc=%s %ss\n' "$scenario/$variant" "$rc" "$((SECONDS - t0))"
}

if [[ "$RESCORE" == 1 ]]; then
  echo "rescoring snapshots in $OUT (cluster untouched)"
  for entry in "${variants[@]}"; do
    set -- $entry
    diagnose "$OUT/$1/$2"
  done
else
  number=0
  for entry in "${variants[@]}"; do
    set -- $entry
    number=$((number + 1))
    while [[ $(jobs -rp | wc -l) -ge $PARALLEL ]]; do sleep 2; done
    echo "  start $1/$2"
    run_one "$1" "$2" "$number" &
    sleep 1
  done
  wait
fi
trap - INT TERM

# ---- scorecard ----------------------------------------------------------------------------
catalog="$here/scenarios"
slug_aliases='[]'
if [[ -n "$ALIASES_CMD" ]]; then
  slug_aliases="$(bash -c "$ALIASES_CMD" 2>/dev/null | jq -c '[.[] | {slug, aliases: (.aliases // [])}]' 2>/dev/null || echo '[]')"
fi
# Maps a catalog slug to the diagnoser's slug (itself when there is no alias).
canonical() {
  jq -rn --arg s "$1" --argjson a "$slug_aliases" \
    'first($a[] | select(.slug == $s or (.aliases | index($s))) | .slug) // $s'
}
pass=0; total=0
tsv="$OUT/scorecard.tsv"
printf 'variant\tsymptom\tseconds\texpected\tgot\tresult\n' >"$tsv"
printf '\n%-46s %-10s %6s  %-52s %-32s %s\n' VARIANT SYMPTOM SECS EXPECTED GOT RESULT
for entry in "${variants[@]}"; do
  set -- $entry
  scenario="$1"; variant="$2"; dir="$OUT/$scenario/$variant"
  total=$((total + 1))
  expected_file="$(ls "$catalog"/*/"$scenario"/fixtures/"$variant"/expected.json 2>/dev/null | head -1)"
  expected="$(jq -r '.root_cause_category' "$expected_file" 2>/dev/null || echo '?')"
  symptom="$(jq -r '.outcome // "error"' "$dir/run.json" 2>/dev/null || echo error)"
  secs="$(jq -r '.seconds // "-"' "$dir/run.json" 2>/dev/null || echo -)"
  got="-"
  if [[ -s "$dir/diagnosis.json" ]]; then
    got="$(jq -r "$DIAG_JQ" "$dir/diagnosis.json" 2>/dev/null || echo 'unparseable')"
  elif [[ -f "$dir/snapshot/k8s.json" ]]; then
    got="diagnoser-error"
  fi
  want="$(canonical "$expected")"
  [[ "$want" != "$expected" ]] && expected="$expected (=$want)"
  if [[ "$got" == "$want" ]]; then
    result=PASS; pass=$((pass + 1))
  elif [[ "$got" == "-" || "$got" == "diagnoser-error" || "$got" == "unparseable" ]]; then
    result=ERROR
  else
    result=FAIL
  fi
  printf '%-46s %-10s %6s  %-52s %-32s %s\n' "$scenario/$variant" "$symptom" "$secs" "$expected" "$got" "$result"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$scenario/$variant" "$symptom" "$secs" "$expected" "$got" "$result" >>"$tsv"
done
echo
diag_bin="${DIAGNOSER%% *}"
diag_when="$(date -u -r "$diag_bin" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo '?')"
echo "score: $pass/$total  (speed $SPEED, context $CONTEXT, scored $(date -u +%Y-%m-%dT%H:%M:%SZ), diagnoser binary built $diag_when)"
echo "details: $OUT/<scenario>/<variant>/{run.log,run.json,snapshot/,diagnosis.json}"
[[ $pass -eq $total ]]
