//! `chaosctl snapshot`: capture a live namespace as an offline fixture
//! (`k8s.json`, `logs.jsonl`, `metrics.json`) in exactly the catalog format.
//!
//! Cluster and metrics access sit behind [`ClusterSource`] and [`MetricsSource`] so the whole
//! pipeline is tested with in-memory fakes.

pub mod cluster;
pub mod logs;
pub mod prometheus;

use std::fs;
use std::future::Future;
use std::path::{Path, PathBuf};

use anyhow::{Context, Result};
use chaos_catalog::{Expected, FixtureKind, K8sSnapshot, LogRecord, MetricsFile};
use serde_json::Value;

pub use prometheus::{MetricsSource, NamedQuery, Window};

use crate::manifests::{LABEL_SCENARIO, LABEL_VARIANT};
use crate::nodeprep::ANNOTATION_PREFIX;

/// Read-only view of a cluster.
pub trait ClusterSource {
    /// Every relevant object in `namespace` (and related cluster-scoped ones), Events included,
    /// as raw API JSON. Secrets may be returned: [`collect`] redacts every value before
    /// anything is written.
    fn objects(&self, namespace: &str) -> impl Future<Output = Result<Vec<Value>>> + Send;

    /// Container logs with kubelet timestamps (`--timestamps`).
    fn logs(&self, req: &LogRequest<'_>) -> impl Future<Output = Result<String>> + Send;
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LogRequest<'a> {
    pub namespace: &'a str,
    pub pod: &'a str,
    pub container: &'a str,
    pub previous: bool,
    pub tail_lines: i64,
}

#[derive(Debug, Clone)]
pub struct Options {
    pub namespace: String,
    pub log_tail: i64,
    pub queries: Vec<NamedQuery>,
    pub window: Window,
}

/// A captured snapshot, ready to be written.
#[derive(Debug, Default)]
pub struct Snapshot {
    pub k8s: K8sSnapshot,
    pub logs: Vec<LogRecord>,
    pub metrics: Option<MetricsFile>,
    /// Non-fatal problems (e.g. a waiting container has no logs yet).
    pub warnings: Vec<String>,
}

/// Collects objects, logs and (optionally) metrics.
pub async fn collect<C, M>(cluster: &C, metrics: Option<&M>, opts: &Options) -> Result<Snapshot>
where
    C: ClusterSource + Sync,
    M: MetricsSource + Sync,
{
    let mut snap = Snapshot::default();
    let mut items = cluster
        .objects(&opts.namespace)
        .await
        .with_context(|| format!("listing objects in namespace {}", opts.namespace))?;
    items.iter_mut().for_each(sanitize);
    items.iter_mut().for_each(redact_secret);
    items.iter_mut().for_each(strip_answers);

    for target in log_targets(&items) {
        let source = format!("{}/{}/{}", opts.namespace, target.pod, target.container);
        let req = LogRequest {
            namespace: &opts.namespace,
            pod: &target.pod,
            container: &target.container,
            previous: target.previous,
            tail_lines: opts.log_tail,
        };
        match cluster.logs(&req).await {
            Ok(text) => snap.logs.extend(
                text.lines()
                    .filter_map(|l| logs::parse_line(l, &source, target.previous)),
            ),
            Err(e) => snap.warnings.push(format!(
                "no {}logs for {source}: {e:#}",
                if target.previous { "previous " } else { "" }
            )),
        }
    }
    snap.logs.sort_by(|a, b| a.ts.cmp(&b.ts));
    snap.k8s = K8sSnapshot { items };

    if let Some(source) = metrics {
        let mut file = MetricsFile::default();
        for q in &opts.queries {
            match prometheus::query(source, q, &opts.namespace, &opts.window).await {
                Ok(series) if series.is_empty() => snap
                    .warnings
                    .push(format!("query `{}` returned no data", q.name)),
                Ok(series) => file.series.extend(series),
                Err(e) => snap.warnings.push(format!("{e:#}")),
            }
        }
        snap.metrics = Some(file);
    }
    Ok(snap)
}

/// Placeholder written instead of every Secret value (base64 of `REDACTED`).
pub const REDACTED_B64: &str = "UkVEQUNURUQ=";

/// Secrets are evidence (does `orders-api-secrets` exist? does it have `DATABASE_URL`?) but
/// their values never are: keep metadata, type and key names, replace every value, and drop
/// `stringData` and annotations (which may embed the whole object).
pub fn redact_secret(obj: &mut Value) {
    if obj.get("kind").and_then(Value::as_str) != Some("Secret") {
        return;
    }
    let Some(map) = obj.as_object_mut() else {
        return;
    };
    map.remove("stringData");
    if let Some(Value::Object(data)) = map.get_mut("data") {
        for v in data.values_mut() {
            *v = Value::String(REDACTED_B64.to_owned());
        }
    }
    if let Some(Value::Object(meta)) = map.get_mut("metadata") {
        meta.remove("annotations");
    }
}

/// Drops bulky, low-signal fields while keeping evidence: `managedFields` keep who changed
/// what and when (manager / operation / time) but lose the field tree.
pub fn sanitize(obj: &mut Value) {
    if obj.get("kind").and_then(Value::as_str) == Some("Node") {
        // Every image cached on the node: large and irrelevant to diagnosis.
        if let Some(status) = obj.get_mut("status").and_then(Value::as_object_mut) {
            status.remove("images");
        }
    }
    let Some(meta) = obj.get_mut("metadata").and_then(Value::as_object_mut) else {
        return;
    };
    if let Some(Value::Array(fields)) = meta.get_mut("managedFields") {
        for entry in fields.iter_mut().filter_map(Value::as_object_mut) {
            entry.remove("fieldsV1");
            entry.remove("fieldsType");
        }
    }
    if let Some(Value::Object(annotations)) = meta.get_mut("annotations") {
        annotations.remove("kubectl.kubernetes.io/last-applied-configuration");
        if annotations.is_empty() {
            meta.remove("annotations");
        }
    }
}

/// Removes chaosctl's own bookkeeping that names the injected scenario, variant or node
/// preparation, from the object and from any pod template inside it. Without this, a diagnosis
/// tool could read the answer off the labels.
pub fn strip_answers(value: &mut Value) {
    match value {
        Value::Object(map) => {
            for field in ["labels", "annotations"] {
                let Some(Value::Object(entries)) = map.get_mut(field) else {
                    continue;
                };
                let before = entries.len();
                entries.retain(|k, _| {
                    k != LABEL_SCENARIO && k != LABEL_VARIANT && !k.starts_with(ANNOTATION_PREFIX)
                });
                if entries.is_empty() && before > 0 {
                    map.remove(field);
                }
            }
            map.values_mut().for_each(strip_answers);
        }
        Value::Array(items) => items.iter_mut().for_each(strip_answers),
        _ => {}
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct LogTarget {
    pod: String,
    container: String,
    previous: bool,
}

/// Which container logs to fetch: every container of every pod, plus the previous instance
/// of containers that restarted (that is where the crash evidence lives).
fn log_targets(items: &[Value]) -> Vec<LogTarget> {
    let mut out = Vec::new();
    for pod in items
        .iter()
        .filter(|o| o.get("kind").and_then(Value::as_str) == Some("Pod"))
    {
        let Some(name) = pod.pointer("/metadata/name").and_then(Value::as_str) else {
            continue;
        };
        for list in ["initContainers", "containers"] {
            let containers = pod
                .pointer(&format!("/spec/{list}"))
                .and_then(Value::as_array)
                .into_iter()
                .flatten();
            for c in containers {
                let Some(cname) = c.get("name").and_then(Value::as_str) else {
                    continue;
                };
                out.push(LogTarget {
                    pod: name.to_owned(),
                    container: cname.to_owned(),
                    previous: false,
                });
                if restart_count(pod, cname) > 0 {
                    out.push(LogTarget {
                        pod: name.to_owned(),
                        container: cname.to_owned(),
                        previous: true,
                    });
                }
            }
        }
    }
    out
}

fn restart_count(pod: &Value, container: &str) -> i64 {
    ["containerStatuses", "initContainerStatuses"]
        .iter()
        .filter_map(|k| {
            pod.pointer(&format!("/status/{k}"))
                .and_then(Value::as_array)
        })
        .flatten()
        .find(|s| s.get("name").and_then(Value::as_str) == Some(container))
        .and_then(|s| s.get("restartCount").and_then(Value::as_i64))
        .unwrap_or(0)
}

/// Files written by [`write`].
#[derive(Debug, Default)]
pub struct Written {
    pub files: Vec<PathBuf>,
}

/// Writes the snapshot into `dir` (created if needed). With `label = Some((scenario, variant))`
/// an `expected.json` skeleton is added unless one already exists.
pub fn write(snap: &Snapshot, dir: &Path, label: Option<(&str, &str)>) -> Result<Written> {
    fs::create_dir_all(dir).with_context(|| format!("creating {}", dir.display()))?;
    let mut written = Written::default();
    let mut put = |kind: FixtureKind, body: String| -> Result<()> {
        let path = dir.join(kind.file_name());
        fs::write(&path, body).with_context(|| format!("writing {}", path.display()))?;
        written.files.push(path);
        Ok(())
    };

    put(
        FixtureKind::K8s,
        serde_json::to_string_pretty(&snap.k8s)? + "\n",
    )?;
    if !snap.logs.is_empty() {
        let mut body = String::new();
        for rec in &snap.logs {
            body.push_str(&serde_json::to_string(rec)?);
            body.push('\n');
        }
        put(FixtureKind::Logs, body)?;
    }
    if let Some(m) = snap.metrics.as_ref().filter(|m| !m.series.is_empty()) {
        put(
            FixtureKind::Metrics,
            serde_json::to_string_pretty(m)? + "\n",
        )?;
    }
    if let Some((scenario, variant)) = label
        && !dir.join(FixtureKind::Expected.file_name()).exists()
    {
        put(
            FixtureKind::Expected,
            serde_json::to_string_pretty(&Expected::skeleton(scenario, variant))? + "\n",
        )?;
    }
    Ok(written)
}

#[cfg(test)]
mod tests {
    use std::collections::HashMap;
    use std::future::ready;
    use std::time::Duration;

    use anyhow::anyhow;
    use serde_json::json;

    use super::*;

    struct FakeCluster {
        objects: Vec<Value>,
        logs: HashMap<(String, bool), String>,
    }

    impl ClusterSource for FakeCluster {
        fn objects(&self, _ns: &str) -> impl Future<Output = Result<Vec<Value>>> + Send {
            ready(Ok(self.objects.clone()))
        }
        fn logs(&self, req: &LogRequest<'_>) -> impl Future<Output = Result<String>> + Send {
            ready(
                self.logs
                    .get(&(req.container.to_owned(), req.previous))
                    .cloned()
                    .ok_or_else(|| anyhow!("container \"{}\" is waiting to start", req.container)),
            )
        }
    }

    struct FakeProm;
    impl MetricsSource for FakeProm {
        fn query_range_raw(
            &self,
            promql: &str,
            _w: &Window,
        ) -> impl Future<Output = Result<String>> + Send {
            let body = if promql.starts_with("container_memory_working_set_bytes") {
                r#"{"status":"success","data":{"resultType":"matrix","result":[
                    {"metric":{"namespace":"shop","pod":"api-1","container":"app"},"values":[[1764583331,"100"],[1764583346,"200"]]}]}}"#
            } else {
                r#"{"status":"success","data":{"resultType":"matrix","result":[]}}"#
            };
            ready(Ok(body.to_owned()))
        }
    }

    fn fake() -> FakeCluster {
        let pod = json!({
            "apiVersion": "v1", "kind": "Pod",
            "metadata": {"name": "api-1", "namespace": "shop",
                "annotations": {"kubectl.kubernetes.io/last-applied-configuration": "{...}"},
                "managedFields": [{"manager": "kubectl", "operation": "Update", "time": "2026-12-01T10:00:00Z",
                    "fieldsType": "FieldsV1", "fieldsV1": {"f:spec": {}}}]},
            "spec": {"containers": [{"name": "app"}, {"name": "shipper"}]},
            "status": {"containerStatuses": [{"name": "app", "restartCount": 3}, {"name": "shipper", "restartCount": 0}]}
        });
        let secret = json!({"apiVersion": "v1", "kind": "Secret",
            "metadata": {"name": "s", "annotations": {"kubectl.kubernetes.io/last-applied-configuration": "{\"data\":{\"k\":\"c2VjcmV0\"}}", "x": "y"}},
            "type": "Opaque", "data": {"k": "c2VjcmV0"}, "stringData": {"plain": "secret"}});
        let event = json!({"apiVersion": "v1", "kind": "Event", "metadata": {"name": "api-1.1"}, "reason": "BackOff"});
        FakeCluster {
            objects: vec![pod, secret, event],
            logs: HashMap::from([
                (("app".into(), false), "2026-12-01T10:05:00Z {\"level\":\"INFO\",\"message\":\"server listening\"}\n".into()),
                (("app".into(), true), "2026-12-01T10:04:59Z {\"level\":\"ERROR\",\"message\":\"cache size=151004 entries\"}\n".into()),
            ]),
        }
    }

    fn opts() -> Options {
        Options {
            namespace: "shop".into(),
            log_tail: 100,
            queries: prometheus::default_queries(),
            window: Window::ending_at(
                "2026-12-01T11:00:00Z".parse().unwrap(),
                Duration::from_secs(3600),
                None,
            )
            .unwrap(),
        }
    }

    #[tokio::test]
    async fn collects_sanitised_objects_logs_and_metrics() {
        let snap = collect(&fake(), Some(&FakeProm), &opts()).await.unwrap();

        let kinds: Vec<_> = snap
            .k8s
            .items
            .iter()
            .map(|o| o["kind"].as_str().unwrap())
            .collect();
        assert_eq!(kinds, ["Pod", "Secret", "Event"]);
        let secret = &snap.k8s.items[1];
        assert_eq!(
            secret["data"],
            json!({"k": REDACTED_B64}),
            "values are redacted"
        );
        assert!(secret.get("stringData").is_none());
        assert!(secret["metadata"].get("annotations").is_none());
        assert!(
            !serde_json::to_string(&snap.k8s)
                .unwrap()
                .contains("c2VjcmV0")
        );
        let meta = &snap.k8s.items[0]["metadata"];
        assert!(meta.get("annotations").is_none());
        assert_eq!(
            meta["managedFields"][0],
            json!({"manager": "kubectl", "operation": "Update", "time": "2026-12-01T10:00:00Z"})
        );

        let mut node = json!({"kind": "Node", "metadata": {"name": "n"}, "status": {"images": [{"names": ["x"]}], "allocatable": {"cpu": "2"}}});
        sanitize(&mut node);
        assert_eq!(node["status"], json!({"allocatable": {"cpu": "2"}}));

        assert_eq!(snap.logs.len(), 2);
        assert_eq!(
            snap.logs[0].message, "cache size=151004 entries",
            "sorted by time"
        );
        assert_eq!(snap.logs[0].extra["previous"], true);
        assert_eq!(snap.logs[1].source, "shop/api-1/app");
        assert!(
            snap.warnings
                .iter()
                .any(|w| w.contains("shop/api-1/shipper"))
        );

        let metrics = snap.metrics.as_ref().unwrap();
        assert_eq!(metrics.series.len(), 1);
        assert_eq!(metrics.series[0].name, "container_memory_working_set_bytes");
        assert!(snap.warnings.iter().any(|w| w.contains("returned no data")));
    }

    #[tokio::test]
    async fn snapshots_do_not_name_the_injected_variant() {
        let mut cluster = fake();
        cluster.objects.push(json!({
            "apiVersion": "apps/v1", "kind": "Deployment",
            "metadata": {"name": "api", "labels": {
                "app": "api", "chaos-lab.dev/scenario": "pod-oomkilled", "chaos-lab.dev/variant": "memory-leak"}},
            "spec": {"template": {"metadata": {"labels": {
                "app": "api", "chaos-lab.dev/scenario": "pod-oomkilled", "chaos-lab.dev/variant": "memory-leak"}}}}
        }));
        cluster.objects.push(json!({
            "apiVersion": "v1", "kind": "Node",
            "metadata": {"name": "n1", "annotations": {
                "prep.chaos-lab.dev/cl-taint-selector-mismatch": "{\"taints\":[]}"}}
        }));
        let snap = collect::<_, FakeProm>(&cluster, None, &opts())
            .await
            .unwrap();
        let text = serde_json::to_string(&snap.k8s).unwrap();
        for answer in ["pod-oomkilled", "memory-leak", "taint-selector-mismatch"] {
            assert!(!text.contains(answer), "{answer} leaked: {text}");
        }
        let deploy = &snap.k8s.items[3];
        assert_eq!(deploy["metadata"]["labels"], json!({"app": "api"}));
        assert_eq!(
            deploy["spec"]["template"]["metadata"]["labels"],
            json!({"app": "api"})
        );
    }

    #[tokio::test]
    async fn written_files_pass_the_catalog_format_checks() {
        let snap = collect(&fake(), Some(&FakeProm), &opts()).await.unwrap();
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("fixtures/memory-leak");
        let written = write(&snap, &dir, Some(("pod-oomkilled", "memory-leak"))).unwrap();
        assert_eq!(written.files.len(), 4);
        for file in &written.files {
            let kind =
                FixtureKind::from_file_name(&file.file_name().unwrap().to_string_lossy()).unwrap();
            let text = fs::read_to_string(file).unwrap();
            kind.check(&text)
                .unwrap_or_else(|e| panic!("{}: {e}", file.display()));
        }
        // An existing expected.json is never overwritten.
        fs::write(dir.join("expected.json"), "keep").unwrap();
        write(&snap, &dir, Some(("pod-oomkilled", "memory-leak"))).unwrap();
        assert_eq!(
            fs::read_to_string(dir.join("expected.json")).unwrap(),
            "keep"
        );
    }

    #[tokio::test]
    async fn metrics_are_optional() {
        let snap = collect::<_, FakeProm>(&fake(), None, &opts())
            .await
            .unwrap();
        assert!(snap.metrics.is_none());
        let tmp = tempfile::tempdir().unwrap();
        let written = write(&snap, tmp.path(), None).unwrap();
        assert_eq!(written.files.len(), 2);
    }
}
