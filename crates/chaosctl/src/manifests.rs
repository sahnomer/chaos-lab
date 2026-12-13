//! Loading and preparing `inject/<variant>/` manifests. Pure functions, no cluster access,
//! so everything here is unit-tested and also powers `--dry-run`.

use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

use anyhow::{Context, Result, anyhow, bail};
use chaos_catalog::plan;
use kube::api::DynamicObject;
use serde::Deserialize;
use serde_json::{Map, Value};

/// Field manager used for server-side apply.
pub const FIELD_MANAGER: &str = "chaosctl";
pub const LABEL_PART_OF: &str = "app.kubernetes.io/part-of";
pub const LABEL_MANAGED_BY: &str = "app.kubernetes.io/managed-by";
pub const LABEL_SCENARIO: &str = "chaos-lab.dev/scenario";
pub const LABEL_VARIANT: &str = "chaos-lab.dev/variant";
/// Annotation recording the `--speed` factor a workload was injected with (absent at 1x).
pub const ANNOTATION_SPEED: &str = "chaos-lab.dev/speed";
/// Repository name of the lab's own image; `--image` rewrites references to it.
pub const FAULTY_APP_REPO: &str = "faulty-app";

/// Kinds that are cluster-scoped. Used for dry-run rendering; a live apply asks the API
/// server via discovery instead.
const CLUSTER_SCOPED: &[&str] = &[
    "Namespace",
    "PersistentVolume",
    "StorageClass",
    "PriorityClass",
    "ClusterRole",
    "ClusterRoleBinding",
    "CustomResourceDefinition",
    "Node",
    "RuntimeClass",
];

pub fn is_cluster_scoped(kind: &str) -> bool {
    CLUSTER_SCOPED.contains(&kind)
}

/// Reads every manifest file in `dir` (sorted, multi-document aware, `plan.yaml` excluded),
/// substituting `${VAR}` references from `vars`.
pub fn load_dir(dir: &Path, vars: &BTreeMap<String, String>) -> Result<Vec<DynamicObject>> {
    let files = plan::manifest_files(dir)?;
    let names: Vec<String> = files
        .iter()
        .filter_map(|p| p.file_name().map(|n| n.to_string_lossy().into_owned()))
        .collect();
    let objects = load_files(dir, &names, vars)?;
    if objects.is_empty() {
        bail!("no Kubernetes manifests found in {}", dir.display());
    }
    Ok(objects)
}

/// Reads the named manifest files of `dir` in the given order, substituting `${VAR}`s.
pub fn load_files(
    dir: &Path,
    names: &[String],
    vars: &BTreeMap<String, String>,
) -> Result<Vec<DynamicObject>> {
    let mut objects = Vec::new();
    for name in names {
        let file = dir.join(name);
        let text =
            fs::read_to_string(&file).with_context(|| format!("reading {}", file.display()))?;
        let text = plan::substitute(&text, vars)
            .map_err(|e| anyhow!(e))
            .with_context(|| format!("expanding {}", file.display()))?;
        objects
            .extend(parse_documents(&text).with_context(|| format!("parsing {}", file.display()))?);
    }
    Ok(objects)
}

/// Parses a multi-document YAML stream into objects, skipping empty documents.
pub fn parse_documents(text: &str) -> Result<Vec<DynamicObject>> {
    let mut out = Vec::new();
    for (i, doc) in serde_yaml_ng::Deserializer::from_str(text).enumerate() {
        let value = serde_yaml_ng::Value::deserialize(doc)?;
        if value.is_null() {
            continue;
        }
        let obj: DynamicObject =
            serde_yaml_ng::from_value(value).with_context(|| format!("document #{}", i + 1))?;
        let types = obj
            .types
            .as_ref()
            .filter(|t| !t.kind.is_empty() && !t.api_version.is_empty());
        if types.is_none() {
            bail!("document #{} has no apiVersion/kind", i + 1);
        }
        if obj.metadata.name.is_none() {
            bail!(
                "document #{} ({}) has no metadata.name",
                i + 1,
                kind_of(&obj)
            );
        }
        out.push(obj);
    }
    Ok(out)
}

pub fn kind_of(obj: &DynamicObject) -> &str {
    obj.types.as_ref().map_or("", |t| t.kind.as_str())
}

pub fn name_of(obj: &DynamicObject) -> &str {
    obj.metadata.name.as_deref().unwrap_or_default()
}

/// `kind/name`, as printed by kubectl.
pub fn display_name(obj: &DynamicObject) -> String {
    format!("{}/{}", kind_of(obj).to_lowercase(), name_of(obj))
}

/// What to stamp onto injected objects.
#[derive(Debug, Clone)]
pub struct Target<'a> {
    pub namespace: &'a str,
    pub scenario: &'a str,
    pub variant: &'a str,
    /// Replacement for `faulty-app` image references: a repository (tag kept) or a full ref.
    pub image: Option<&'a str>,
}

/// Namespaces, labels and image overrides; returns objects in apply order.
pub fn prepare(mut objects: Vec<DynamicObject>, target: &Target<'_>) -> Vec<DynamicObject> {
    for obj in &mut objects {
        let kind = kind_of(obj).to_owned();
        if is_cluster_scoped(&kind) {
            obj.metadata.namespace = None;
        } else {
            obj.metadata.namespace = Some(target.namespace.to_owned());
        }
        let labels = obj.metadata.labels.get_or_insert_with(Default::default);
        for (k, v) in chaos_labels(target) {
            labels.insert(k.to_owned(), v.to_owned());
        }
        if let Some(template_meta) = pod_template_metadata(&kind, &mut obj.data) {
            let labels = template_meta
                .entry("labels")
                .or_insert_with(|| Value::Object(Map::new()));
            if let Value::Object(labels) = labels {
                for (k, v) in chaos_labels(target) {
                    labels.insert(k.to_owned(), Value::String(v.to_owned()));
                }
            }
        }
        if let Some(image) = target.image {
            rewrite_images(&mut obj.data, image);
        }
    }
    objects.sort_by_key(|o| apply_rank(kind_of(o)));
    objects
}

fn chaos_labels<'a>(t: &Target<'a>) -> [(&'static str, &'a str); 4] {
    [
        (LABEL_PART_OF, "chaos-lab"),
        (LABEL_MANAGED_BY, FIELD_MANAGER),
        (LABEL_SCENARIO, t.scenario),
        (LABEL_VARIANT, t.variant),
    ]
}

/// `metadata` of the pod template for workload kinds, created if absent.
fn pod_template_metadata<'v>(
    kind: &str,
    data: &'v mut Value,
) -> Option<&'v mut Map<String, Value>> {
    let pointer = match kind {
        "Deployment" | "StatefulSet" | "DaemonSet" | "ReplicaSet" | "Job" => "/spec/template",
        "CronJob" => "/spec/jobTemplate/spec/template",
        _ => return None,
    };
    let template = data.pointer_mut(pointer)?.as_object_mut()?;
    template
        .entry("metadata")
        .or_insert_with(|| Value::Object(Map::new()))
        .as_object_mut()
}

/// Lower rank applies first: namespaces and storage before the workloads that need them.
pub fn apply_rank(kind: &str) -> u8 {
    match kind {
        "Namespace" => 0,
        "CustomResourceDefinition" => 1,
        "StorageClass" | "PersistentVolume" | "PriorityClass" | "ClusterRole"
        | "ClusterRoleBinding" => 2,
        "ServiceAccount"
        | "ConfigMap"
        | "Secret"
        | "PersistentVolumeClaim"
        | "Role"
        | "RoleBinding" => 3,
        "Service" => 4,
        "Deployment" | "StatefulSet" | "DaemonSet" | "ReplicaSet" | "Job" | "CronJob" | "Pod" => 5,
        _ => 6,
    }
}

/// Splits `registry/path/repo:tag` into (`registry/path/repo`, `Some(tag)`); digests are kept
/// on the repository side untouched.
fn split_image(image: &str) -> (&str, Option<&str>) {
    if image.contains('@') {
        return (image, None);
    }
    let last_slash = image.rfind('/').map_or(0, |i| i + 1);
    match image[last_slash..].rfind(':') {
        Some(i) => (&image[..last_slash + i], Some(&image[last_slash + i + 1..])),
        None => (image, None),
    }
}

fn repo_name(repository: &str) -> &str {
    repository.rsplit('/').next().unwrap_or(repository)
}

/// Rewrites every container image whose repository is `faulty-app`.
/// `replacement` without a tag keeps the original tag (so `-amd64` variants stay intact).
fn rewrite_images(value: &mut Value, replacement: &str) {
    match value {
        Value::Object(map) => {
            for key in ["containers", "initContainers", "ephemeralContainers"] {
                if let Some(Value::Array(containers)) = map.get_mut(key) {
                    for c in containers.iter_mut() {
                        if let Some(Value::String(image)) = c.get_mut("image")
                            && let Some(new) = override_image(image, replacement)
                        {
                            *image = new;
                        }
                    }
                }
            }
            for v in map.values_mut() {
                rewrite_images(v, replacement);
            }
        }
        Value::Array(items) => items
            .iter_mut()
            .for_each(|v| rewrite_images(v, replacement)),
        _ => {}
    }
}

fn override_image(current: &str, replacement: &str) -> Option<String> {
    let (repo, tag) = split_image(current);
    if repo_name(repo) != FAULTY_APP_REPO {
        return None;
    }
    let (new_repo, new_tag) = split_image(replacement);
    Some(match (new_tag, tag) {
        (Some(_), _) | (None, None) => replacement.to_owned(),
        (None, Some(tag)) => format!("{new_repo}:{tag}"),
    })
}

/// How an env var reacts to `--speed` (see [`scale_for_speed`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SpeedRule {
    /// A rate that drives time-to-symptom: multiplied by the factor.
    Multiply,
    /// A delay until the symptom: divided by the factor (at least 1).
    Divide,
}

/// The documented `--speed` convention: `FAULTY_*_BYTES_PER_SEC` and
/// `FAULTY_*_BYTES_PER_REQUEST` are multiplied, `FAULTY_*_AFTER_SECS` is divided. Nothing
/// else changes: request rates, payload sizes, limits, probe timings and startup delays keep
/// their realistic values, because they define *which* failure happens, not how soon.
pub fn speed_rule(env_name: &str) -> Option<SpeedRule> {
    if !env_name.starts_with("FAULTY_") {
        return None;
    }
    if env_name.ends_with("_BYTES_PER_SEC") || env_name.ends_with("_BYTES_PER_REQUEST") {
        Some(SpeedRule::Multiply)
    } else if env_name.ends_with("_AFTER_SECS") {
        Some(SpeedRule::Divide)
    } else {
        None
    }
}

/// Applies a `--speed` factor to the env of every container in every pod template and
/// stamps [`ANNOTATION_SPEED`] on changed workloads. A factor of 1 is a no-op.
pub fn scale_for_speed(objects: &mut [DynamicObject], factor: f64) {
    if (factor - 1.0).abs() < f64::EPSILON {
        return;
    }
    for obj in objects.iter_mut() {
        let kind = kind_of(obj).to_owned();
        let pointer = match kind.as_str() {
            "Deployment" | "StatefulSet" | "DaemonSet" | "ReplicaSet" | "Job" => {
                "/spec/template/spec"
            }
            "CronJob" => "/spec/jobTemplate/spec/template/spec",
            "Pod" => "/spec",
            _ => continue,
        };
        let Some(spec) = obj.data.pointer_mut(pointer) else {
            continue;
        };
        let mut changed = false;
        for key in ["containers", "initContainers"] {
            let Some(Value::Array(containers)) = spec.get_mut(key) else {
                continue;
            };
            for env in containers
                .iter_mut()
                .filter_map(|c| c.get_mut("env").and_then(Value::as_array_mut))
            {
                for var in env.iter_mut() {
                    let Some(rule) = var.get("name").and_then(Value::as_str).and_then(speed_rule)
                    else {
                        continue;
                    };
                    let Some(Value::String(value)) = var.get_mut("value") else {
                        continue;
                    };
                    let Ok(n) = value.trim().parse::<f64>() else {
                        continue;
                    };
                    let scaled = match rule {
                        SpeedRule::Multiply => (n * factor).round(),
                        SpeedRule::Divide => (n / factor).round().max(1.0),
                    };
                    *value = format!("{}", scaled as u64);
                    changed = true;
                }
            }
        }
        if changed {
            obj.metadata
                .annotations
                .get_or_insert_with(Default::default)
                .insert(ANNOTATION_SPEED.to_owned(), format!("{factor}"));
        }
    }
}

/// Renders objects as a multi-document YAML stream (for `--dry-run`).
pub fn to_yaml(objects: &[DynamicObject]) -> Result<String> {
    let mut out = String::new();
    for obj in objects {
        out.push_str("---\n");
        out.push_str(&serde_yaml_ng::to_string(obj)?);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    const MANIFEST: &str = r"
apiVersion: apps/v1
kind: Deployment
metadata:
  name: checkout-api
spec:
  selector: {matchLabels: {app: checkout-api}}
  template:
    metadata: {labels: {app: checkout-api}}
    spec:
      initContainers:
        - {name: init, image: busybox:1.36}
      containers:
        - {name: app, image: faulty-app:0.1.0}
        - {name: shipper, image: 'registry.local:5000/team/faulty-app:0.1.0-amd64'}
---
---
apiVersion: v1
kind: PersistentVolume
metadata: {name: pv-a, namespace: should-be-dropped}
spec: {capacity: {storage: 1Gi}}
---
apiVersion: v1
kind: Service
metadata: {name: checkout-api}
spec: {ports: [{port: 8080}]}
";

    fn target(image: Option<&str>) -> Target<'_> {
        Target {
            namespace: "chaos",
            scenario: "pod-oomkilled",
            variant: "memory-leak",
            image,
        }
    }

    #[test]
    fn parses_and_skips_empty_documents() {
        let objs = parse_documents(MANIFEST).unwrap();
        assert_eq!(objs.len(), 3);
        assert_eq!(display_name(&objs[0]), "deployment/checkout-api");
        assert!(parse_documents("kind: Pod\nmetadata: {name: x}\n").is_err());
        assert!(parse_documents("apiVersion: v1\nkind: Pod\nmetadata: {}\n").is_err());
    }

    #[test]
    fn prepare_sets_namespace_labels_and_order() {
        let objs = prepare(parse_documents(MANIFEST).unwrap(), &target(None));
        let kinds: Vec<_> = objs.iter().map(kind_of).collect();
        assert_eq!(kinds, ["PersistentVolume", "Service", "Deployment"]);
        assert_eq!(objs[0].metadata.namespace, None);
        assert_eq!(objs[1].metadata.namespace.as_deref(), Some("chaos"));
        let labels = objs[2].metadata.labels.as_ref().unwrap();
        assert_eq!(labels[LABEL_SCENARIO], "pod-oomkilled");
        assert_eq!(labels[LABEL_PART_OF], "chaos-lab");
        let tpl = &objs[2].data["spec"]["template"]["metadata"]["labels"];
        assert_eq!(tpl["app"], "checkout-api", "existing labels are kept");
        assert_eq!(tpl[LABEL_VARIANT], "memory-leak");
    }

    #[test]
    fn image_override_keeps_tags_and_ignores_other_images() {
        let ecr = "123456789012.dkr.ecr.eu-west-1.amazonaws.com/faulty-app";
        let objs = prepare(parse_documents(MANIFEST).unwrap(), &target(Some(ecr)));
        let spec = &objs[2].data["spec"]["template"]["spec"];
        assert_eq!(spec["containers"][0]["image"], format!("{ecr}:0.1.0"));
        assert_eq!(spec["containers"][1]["image"], format!("{ecr}:0.1.0-amd64"));
        assert_eq!(spec["initContainers"][0]["image"], "busybox:1.36");

        assert_eq!(
            override_image("faulty-app:0.1.0", "ghcr.io/x/faulty-app:9"),
            Some("ghcr.io/x/faulty-app:9".into())
        );
        assert_eq!(
            override_image("faulty-app", "r/faulty-app"),
            Some("r/faulty-app".into())
        );
        assert_eq!(override_image("nginx:1", "r/faulty-app"), None);
        assert_eq!(
            split_image("localhost:5000/faulty-app"),
            ("localhost:5000/faulty-app", None)
        );
    }

    #[test]
    fn speed_scales_only_documented_rates() {
        let yaml = r#"
apiVersion: apps/v1
kind: Deployment
metadata: {name: a}
spec:
  template:
    spec:
      containers:
        - name: app
          image: faulty-app:0.1.0
          env:
            - {name: FAULTY_LEAK_BYTES_PER_SEC, value: "131072"}
            - {name: FAULTY_LEAK_BYTES_PER_REQUEST, value: "10"}
            - {name: FAULTY_CRASH_AFTER_SECS, value: "600"}
            - {name: FAULTY_LOADGEN_RPS, value: "60"}
            - {name: FAULTY_STARTUP_DEPENDENCY_CONNECT_SECS, value: "45"}
            - {name: OTHER_BYTES_PER_SEC, value: "1"}
---
apiVersion: v1
kind: Service
metadata: {name: a}
"#;
        let mut objs = parse_documents(yaml).unwrap();
        scale_for_speed(&mut objs, 1.0);
        assert!(objs[0].metadata.annotations.is_none(), "1x is a no-op");
        scale_for_speed(&mut objs, 4.0);
        let env = &objs[0].data["spec"]["template"]["spec"]["containers"][0]["env"];
        let values: Vec<_> = env
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["value"].as_str().unwrap())
            .collect();
        assert_eq!(values, ["524288", "40", "150", "60", "45", "1"]);
        assert_eq!(
            objs[0].metadata.annotations.as_ref().unwrap()[ANNOTATION_SPEED],
            "4"
        );
        assert!(objs[1].metadata.annotations.is_none());
        assert_eq!(
            speed_rule("FAULTY_CRASH_AFTER_SECS"),
            Some(SpeedRule::Divide)
        );
    }

    #[test]
    fn load_dir_substitutes_and_skips_plan() {
        let tmp = tempfile::tempdir().unwrap();
        fs::write(
            tmp.path().join("pv.yaml"),
            "apiVersion: v1\nkind: PersistentVolume\nmetadata: {name: data-${NAMESPACE}}\n",
        )
        .unwrap();
        fs::write(tmp.path().join("plan.yaml"), "steps: []\n").unwrap();
        let vars = BTreeMap::from([("NAMESPACE".to_owned(), "cl-x".to_owned())]);
        let objs = load_dir(tmp.path(), &vars).unwrap();
        assert_eq!(objs.len(), 1);
        assert_eq!(name_of(&objs[0]), "data-cl-x");
        assert!(load_dir(tmp.path(), &BTreeMap::new()).is_err());
    }

    #[test]
    fn dry_run_yaml_round_trips() {
        let objs = prepare(parse_documents(MANIFEST).unwrap(), &target(None));
        let yaml = to_yaml(&objs).unwrap();
        assert_eq!(parse_documents(&yaml).unwrap().len(), 3);
        assert!(yaml.contains("namespace: chaos"));
    }
}
