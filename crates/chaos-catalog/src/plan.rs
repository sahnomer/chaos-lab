//! Inject plans: the optional `inject/<variant>/plan.yaml`.
//!
//! Without a plan, a variant is "apply every manifest in the directory at once". A plan adds
//! what a single apply cannot express:
//!
//! * **ordered steps** with waits and pauses, so history exists (a healthy deploy, *then* the
//!   rollout that breaks it),
//! * **node preparation** (labels / taints) that `chaosctl reset` reverts,
//! * **variables** (`${NAME}`) that differ between the local k3d lab and EKS, plus the
//!   built-in `${NAMESPACE}` for cluster-scoped object names,
//! * **run defaults**: the condition that means "the symptom is visible" for `chaosctl run`.
//!
//! ```yaml
//! vars:
//!   ZONE: {local: eu-west-1a, eks: eu-west-1c}
//! nodePrep:
//!   - nodes: one-worker            # one-worker | all
//!     labs: [local, eks]           # default: both
//!     labels: {workload: gpu}
//!     taints: [{key: nvidia.com/gpu, value: "true", effect: NoSchedule}]
//! steps:
//!   - apply: [01-healthy.yaml]
//!     waitFor: [available]
//!     timeout: 3m
//!     pause: 10m                   # realistic duration; divided by chaosctl --speed
//!   - apply: [02-rollout.yaml]
//! run:
//!   waitFor: ["restarts>=2"]
//!   timeout: 15m
//! ```

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::fs;
use std::path::{Path, PathBuf};
use std::str::FromStr;
use std::sync::LazyLock;
use std::time::Duration;

use regex::Regex;
use serde::{Deserialize, Deserializer, Serialize};

/// File name of the plan inside an inject directory. It is never applied as a manifest.
pub const PLAN_FILE: &str = "plan.yaml";

/// Variable every manifest may use: the target namespace.
pub const NAMESPACE_VAR: &str = "NAMESPACE";

#[derive(Debug, thiserror::Error)]
pub enum PlanError {
    #[error("i/o error reading {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("{path}: {message}")]
    Invalid { path: PathBuf, message: String },
}

/// Where a variant is being reproduced. Selects per-lab variables and node preparation.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Lab {
    /// k3d (or kind/minikube/Docker Desktop): one arm64 or amd64 machine, flannel, no AWS.
    Local,
    /// The AWS lab (`lab/aws`): EKS on Graviton spot.
    Eks,
}

impl Lab {
    pub const ALL: [Lab; 2] = [Lab::Local, Lab::Eks];
}

impl fmt::Display for Lab {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Local => "local",
            Self::Eks => "eks",
        })
    }
}

/// A duration written as `90s`, `5m`, `1h30m` (humantime syntax).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(into = "String")]
pub struct HumanDuration(pub Duration);

impl From<HumanDuration> for String {
    fn from(d: HumanDuration) -> Self {
        humantime::format_duration(d.0).to_string()
    }
}

impl<'de> Deserialize<'de> for HumanDuration {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        let s = String::deserialize(d)?;
        humantime::parse_duration(&s)
            .map(HumanDuration)
            .map_err(|e| serde::de::Error::custom(format!("invalid duration `{s}`: {e}")))
    }
}

/// A variable that is the same everywhere or differs per lab.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum VarValue {
    Same(String),
    PerLab { local: String, eks: String },
}

impl VarValue {
    pub fn for_lab(&self, lab: Lab) -> &str {
        match self {
            Self::Same(v) => v,
            Self::PerLab { local, eks } => {
                if lab == Lab::Local {
                    local
                } else {
                    eks
                }
            }
        }
    }
}

/// Which nodes a [`NodePrep`] touches.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum NodePick {
    /// One schedulable node, preferring workers over control-plane nodes (sorted by name).
    OneWorker,
    /// Every node.
    All,
}

/// A taint to add (`effect` is `NoSchedule` or `PreferNoSchedule`; `NoExecute` is rejected
/// by the linter because it would evict unrelated pods).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Taint {
    pub key: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub value: Option<String>,
    pub effect: String,
}

/// Labels and taints added to nodes before the manifests are applied; reverted by reset.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct NodePrep {
    pub nodes: NodePick,
    /// Labs this preparation applies to (empty: every lab).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub labs: Vec<Lab>,
    #[serde(default)]
    pub labels: BTreeMap<String, String>,
    #[serde(default)]
    pub taints: Vec<Taint>,
}

impl NodePrep {
    pub fn applies_to(&self, lab: Lab) -> bool {
        self.labs.is_empty() || self.labs.contains(&lab)
    }
}

/// One file or a list of files.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(untagged)]
enum OneOrMany {
    One(String),
    Many(Vec<String>),
}

impl From<OneOrMany> for Vec<String> {
    fn from(v: OneOrMany) -> Self {
        match v {
            OneOrMany::One(s) => vec![s],
            OneOrMany::Many(v) => v,
        }
    }
}

fn one_or_many<'de, D: Deserializer<'de>>(d: D) -> Result<Vec<String>, D::Error> {
    OneOrMany::deserialize(d).map(Into::into)
}

/// An ordered step: apply files, then optionally wait for conditions, then pause.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Step {
    /// Manifest files (relative to the inject directory) applied together.
    #[serde(deserialize_with = "one_or_many")]
    pub apply: Vec<String>,
    /// Conditions that must all hold before the next step (see [`Condition`]).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub wait_for: Vec<String>,
    /// Realistic upper bound for `waitFor` (chaosctl divides it by `--speed`, floor 2m).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub timeout: Option<HumanDuration>,
    /// Realistic time to let the step "live" before the next one (divided by `--speed`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pause: Option<HumanDuration>,
    /// Free text printed when the step runs.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub note: Option<String>,
}

/// Defaults for `chaosctl run`.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct RunDefaults {
    /// "The symptom is now visible": conditions that must all hold before the snapshot.
    #[serde(default)]
    pub wait_for: Vec<String>,
    /// Realistic upper bound (chaosctl divides it by `--speed`, floor 3m).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub timeout: Option<HumanDuration>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct InjectPlan {
    #[serde(default)]
    pub vars: BTreeMap<String, VarValue>,
    #[serde(default)]
    pub node_prep: Vec<NodePrep>,
    /// Ordered steps. Empty: apply every manifest file at once.
    #[serde(default)]
    pub steps: Vec<Step>,
    #[serde(default)]
    pub run: RunDefaults,
}

impl InjectPlan {
    /// Reads `dir/plan.yaml` if present.
    pub fn load(dir: &Path) -> Result<Option<Self>, PlanError> {
        let path = dir.join(PLAN_FILE);
        if !path.is_file() {
            return Ok(None);
        }
        let text = fs::read_to_string(&path).map_err(|source| PlanError::Io {
            path: path.clone(),
            source,
        })?;
        serde_yaml_ng::from_str(&text)
            .map(Some)
            .map_err(|e| PlanError::Invalid {
                path,
                message: e.to_string(),
            })
    }

    /// Reads the plan, or synthesizes the implicit one (a single step applying every file).
    pub fn load_or_implicit(dir: &Path) -> Result<Self, PlanError> {
        let mut plan = Self::load(dir)?.unwrap_or_default();
        if plan.steps.is_empty() {
            let files = manifest_files(dir)?;
            plan.steps.push(Step {
                apply: files.iter().map(|p| crate::catalog::file_name(p)).collect(),
                wait_for: vec![],
                timeout: None,
                pause: None,
                note: None,
            });
        }
        Ok(plan)
    }

    /// Variables for `lab`, with `NAMESPACE` set.
    pub fn vars_for(&self, lab: Lab, namespace: &str) -> BTreeMap<String, String> {
        let mut vars: BTreeMap<String, String> = self
            .vars
            .iter()
            .map(|(k, v)| (k.clone(), v.for_lab(lab).to_owned()))
            .collect();
        vars.insert(NAMESPACE_VAR.to_owned(), namespace.to_owned());
        vars
    }

    /// Parsed `run.waitFor` conditions.
    pub fn run_conditions(&self) -> Result<Vec<Condition>, String> {
        self.run.wait_for.iter().map(|c| c.parse()).collect()
    }
}

/// Every `*.yaml` / `*.yml` manifest file in `dir` except the plan, sorted by name.
pub fn manifest_files(dir: &Path) -> Result<Vec<PathBuf>, PlanError> {
    let read = fs::read_dir(dir).map_err(|source| PlanError::Io {
        path: dir.to_path_buf(),
        source,
    })?;
    let mut files: Vec<PathBuf> = read
        .filter_map(|e| e.ok().map(|e| e.path()))
        .filter(|p| {
            p.is_file()
                && p.extension()
                    .is_some_and(|ext| ext == "yaml" || ext == "yml")
                && p.file_name().is_some_and(|n| n != PLAN_FILE)
        })
        .collect();
    files.sort();
    Ok(files)
}

static VAR_REF: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}").expect("valid regex"));

/// Names of the `${VAR}` references in `text`.
pub fn referenced_vars(text: &str) -> BTreeSet<String> {
    VAR_REF
        .captures_iter(text)
        .map(|c| c[1].to_owned())
        .collect()
}

/// Replaces every `${VAR}`; an undefined variable is an error (listing all of them).
pub fn substitute(text: &str, vars: &BTreeMap<String, String>) -> Result<String, String> {
    let missing: Vec<String> = referenced_vars(text)
        .into_iter()
        .filter(|v| !vars.contains_key(v))
        .collect();
    if !missing.is_empty() {
        return Err(format!("undefined variable(s): {}", missing.join(", ")));
    }
    Ok(VAR_REF
        .replace_all(text, |c: &regex::Captures<'_>| vars[&c[1]].clone())
        .into_owned())
}

/// A condition chaosctl can wait for (`--wait-for`, `waitFor:`). All conditions are
/// evaluated against the target namespace.
///
/// | Syntax | Holds when |
/// |---|---|
/// | `available` | every Deployment / StatefulSet has rolled out and all replicas are available |
/// | `restarts>=N` | some container has restarted at least N times |
/// | `reason=X` | some container is waiting / terminated / last terminated with reason X (`OOMKilled`, `CrashLoopBackOff`, `StartError`, ...) |
/// | `event=X` or `event=X~text` | an Event with reason X exists (whose message contains `text`) |
/// | `pending>=DUR` | some pod has been in phase Pending for at least DUR |
/// | `elapsed>=DUR` | DUR has passed since the wait started |
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Condition {
    Available,
    Restarts(u32),
    Reason(String),
    Event {
        reason: String,
        contains: Option<String>,
    },
    Pending(Duration),
    Elapsed(Duration),
}

impl FromStr for Condition {
    type Err = String;

    fn from_str(s: &str) -> Result<Self, Self::Err> {
        let s = s.trim();
        let dur = |v: &str| {
            humantime::parse_duration(v.trim()).map_err(|e| format!("`{s}`: bad duration: {e}"))
        };
        let nonempty = |v: &str| {
            let v = v.trim();
            if v.is_empty() {
                Err(format!("`{s}`: missing value"))
            } else {
                Ok(v.to_owned())
            }
        };
        if s == "available" {
            return Ok(Self::Available);
        }
        if let Some(v) = s.strip_prefix("restarts>=") {
            return v
                .trim()
                .parse()
                .map(Self::Restarts)
                .map_err(|e| format!("`{s}`: {e}"));
        }
        if let Some(v) = s.strip_prefix("reason=") {
            return nonempty(v).map(Self::Reason);
        }
        if let Some(v) = s.strip_prefix("event=") {
            let (reason, contains) = match v.split_once('~') {
                Some((r, c)) => (r, Some(nonempty(c)?)),
                None => (v, None),
            };
            return Ok(Self::Event {
                reason: nonempty(reason)?,
                contains,
            });
        }
        if let Some(v) = s.strip_prefix("pending>=") {
            return dur(v).map(Self::Pending);
        }
        if let Some(v) = s.strip_prefix("elapsed>=") {
            return dur(v).map(Self::Elapsed);
        }
        Err(format!(
            "unknown condition `{s}` (expected available, restarts>=N, reason=X, event=X[~text], pending>=DUR or elapsed>=DUR)"
        ))
    }
}

impl fmt::Display for Condition {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Available => f.write_str("available"),
            Self::Restarts(n) => write!(f, "restarts>={n}"),
            Self::Reason(r) => write!(f, "reason={r}"),
            Self::Event {
                reason,
                contains: None,
            } => write!(f, "event={reason}"),
            Self::Event {
                reason,
                contains: Some(c),
            } => write!(f, "event={reason}~{c}"),
            Self::Pending(d) => write!(f, "pending>={}", humantime::format_duration(*d)),
            Self::Elapsed(d) => write!(f, "elapsed>={}", humantime::format_duration(*d)),
        }
    }
}

/// Problems with a plan and its directory, as human-readable messages (used by the linter).
pub fn check_dir(dir: &Path) -> Vec<(PathBuf, bool, String)> {
    // (path, is_error, message)
    let mut out = Vec::new();
    let plan = match InjectPlan::load(dir) {
        Ok(p) => p,
        Err(e) => {
            out.push((dir.join(PLAN_FILE), true, e.to_string()));
            return out;
        }
    };
    let files = match manifest_files(dir) {
        Ok(f) => f,
        Err(e) => {
            out.push((dir.to_path_buf(), true, e.to_string()));
            return out;
        }
    };
    let plan_path = dir.join(PLAN_FILE);
    let plan_ref = plan.as_ref();
    for file in &files {
        let Ok(text) = fs::read_to_string(file) else {
            continue;
        };
        for var in referenced_vars(&text) {
            let defined =
                var == NAMESPACE_VAR || plan_ref.is_some_and(|p| p.vars.contains_key(&var));
            if !defined {
                out.push((
                    file.clone(),
                    true,
                    format!("uses `${{{var}}}` but {PLAN_FILE} does not define it"),
                ));
            }
        }
    }
    let Some(plan) = plan_ref else {
        return out;
    };
    let names: BTreeSet<String> = files.iter().map(|p| crate::catalog::file_name(p)).collect();
    let mut applied = BTreeSet::new();
    for (i, step) in plan.steps.iter().enumerate() {
        if step.apply.is_empty() {
            out.push((
                plan_path.clone(),
                true,
                format!("step {} applies nothing", i + 1),
            ));
        }
        for f in &step.apply {
            if !names.contains(f) {
                out.push((
                    plan_path.clone(),
                    true,
                    format!(
                        "step {} applies `{f}`, which is not a manifest in this directory",
                        i + 1
                    ),
                ));
            }
            applied.insert(f.clone());
        }
        for c in &step.wait_for {
            if let Err(e) = c.parse::<Condition>() {
                out.push((plan_path.clone(), true, format!("step {}: {e}", i + 1)));
            }
        }
    }
    if !plan.steps.is_empty() {
        for f in names.difference(&applied) {
            out.push((
                dir.join(f),
                false,
                format!("not applied by any step of {PLAN_FILE}"),
            ));
        }
    }
    for c in &plan.run.wait_for {
        if let Err(e) = c.parse::<Condition>() {
            out.push((plan_path.clone(), true, format!("run.waitFor: {e}")));
        }
    }
    check_node_prep(plan, &plan_path, &mut out);
    out
}

fn check_node_prep(plan: &InjectPlan, plan_path: &Path, out: &mut Vec<(PathBuf, bool, String)>) {
    for prep in &plan.node_prep {
        if prep.labels.is_empty() && prep.taints.is_empty() {
            out.push((
                plan_path.to_path_buf(),
                true,
                "nodePrep entry changes nothing".to_owned(),
            ));
        }
        for t in &prep.taints {
            match t.effect.as_str() {
                "NoSchedule" | "PreferNoSchedule" => {}
                "NoExecute" => out.push((
                    plan_path.to_path_buf(),
                    true,
                    format!(
                        "taint `{}`: NoExecute would evict unrelated pods; use NoSchedule",
                        t.key
                    ),
                )),
                other => out.push((
                    plan_path.to_path_buf(),
                    true,
                    format!("taint `{}`: unknown effect `{other}`", t.key),
                )),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const PLAN: &str = r#"
vars:
  ZONE: {local: eu-west-1a, eks: eu-west-1c}
  APP: same
nodePrep:
  - nodes: one-worker
    labels: {workload: gpu}
    taints: [{key: nvidia.com/gpu, value: "true", effect: NoSchedule}]
  - nodes: all
    labs: [local]
    labels: {topology.ebs.csi.aws.com/zone: eu-west-1b}
steps:
  - apply: 01-a.yaml
    waitFor: [available]
    pause: 10m
  - apply: [02-b.yaml]
run:
  waitFor: ["restarts>=2", "event=FailedScheduling~untolerated taint"]
  timeout: 15m
"#;

    #[test]
    fn parses_plan() {
        let p: InjectPlan = serde_yaml_ng::from_str(PLAN).unwrap();
        assert_eq!(p.steps[0].apply, ["01-a.yaml"]);
        assert_eq!(
            p.steps[0].pause,
            Some(HumanDuration(Duration::from_secs(600)))
        );
        assert_eq!(p.node_prep[0].nodes, NodePick::OneWorker);
        assert!(p.node_prep[0].applies_to(Lab::Eks));
        assert!(!p.node_prep[1].applies_to(Lab::Eks));
        let vars = p.vars_for(Lab::Eks, "cl-x");
        assert_eq!(vars["ZONE"], "eu-west-1c");
        assert_eq!(vars["APP"], "same");
        assert_eq!(vars[NAMESPACE_VAR], "cl-x");
        assert_eq!(p.run_conditions().unwrap().len(), 2);
        assert!(
            serde_yaml_ng::from_str::<InjectPlan>("steps: [{apply: a.yaml, bogus: 1}]").is_err()
        );
        assert!(serde_yaml_ng::from_str::<InjectPlan>("run: {timeout: soon}").is_err());
    }

    #[test]
    fn conditions_round_trip() {
        for s in [
            "available",
            "restarts>=3",
            "reason=OOMKilled",
            "event=FailedScheduling",
            "event=FailedScheduling~untolerated taint",
            "pending>=1m",
            "elapsed>=30s",
        ] {
            let c: Condition = s.parse().unwrap();
            assert_eq!(c.to_string(), s);
        }
        assert_eq!(
            "pending>=90s".parse::<Condition>().unwrap(),
            Condition::Pending(Duration::from_secs(90))
        );
        for bad in [
            "restarts>=x",
            "reason=",
            "event=~x",
            "pending>=soon",
            "ready",
        ] {
            assert!(bad.parse::<Condition>().is_err(), "{bad}");
        }
    }

    #[test]
    fn substitutes_variables() {
        let vars = BTreeMap::from([("NAMESPACE".to_owned(), "cl-a".to_owned())]);
        assert_eq!(substitute("pv-${NAMESPACE}", &vars).unwrap(), "pv-cl-a");
        assert_eq!(substitute("no vars $HOME", &vars).unwrap(), "no vars $HOME");
        let err = substitute("${A} ${B} ${NAMESPACE}", &vars).unwrap_err();
        assert!(err.contains("A, B"), "{err}");
    }

    #[test]
    fn checks_directory() {
        let tmp = tempfile::tempdir().unwrap();
        let d = tmp.path();
        fs::write(d.join("01-a.yaml"), "name: ${NAMESPACE}-${ZONE}").unwrap();
        fs::write(d.join("02-b.yaml"), "x: ${UNDEFINED}").unwrap();
        fs::write(d.join("03-orphan.yaml"), "x: 1").unwrap();
        fs::write(
            d.join(PLAN_FILE),
            "vars: {ZONE: z}\nnodePrep: [{nodes: all, taints: [{key: k, effect: NoExecute}]}]\nsteps:\n  - {apply: [01-a.yaml, missing.yaml], waitFor: [bogus]}\n  - {apply: 02-b.yaml}\n",
        )
        .unwrap();
        let msgs: Vec<String> = check_dir(d).into_iter().map(|(_, _, m)| m).collect();
        let joined = msgs.join("\n");
        assert!(joined.contains("${UNDEFINED}"), "{joined}");
        assert!(joined.contains("missing.yaml"), "{joined}");
        assert!(joined.contains("unknown condition `bogus`"), "{joined}");
        assert!(joined.contains("not applied by any step"), "{joined}");
        assert!(joined.contains("NoExecute"), "{joined}");
        assert!(!joined.contains("${ZONE}"), "{joined}");

        let implicit = InjectPlan::load_or_implicit(d);
        assert!(implicit.is_ok());
        let files = manifest_files(d).unwrap();
        assert_eq!(files.len(), 3, "plan.yaml is not a manifest");
    }
}
