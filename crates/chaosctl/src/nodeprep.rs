//! Reversible node preparation (`nodePrep` in `plan.yaml`).
//!
//! Some variants need a node to look a certain way: a tainted "GPU pool" node, or nodes in
//! zones other than the volume's. chaosctl adds those labels / taints and writes what it
//! changed into a per-namespace annotation on the node (`prep.chaos-lab.dev/<namespace>`), so
//! `chaosctl reset` restores exactly the previous state: labels that existed before get their
//! old value back, taints that existed before are left alone.
//!
//! Planning is pure (tested without a cluster); the async functions are thin kube-rs calls.

use std::collections::BTreeMap;

use anyhow::{Context, Result, bail};
use chaos_catalog::Lab;
use chaos_catalog::plan::{NodePick, NodePrep};
use k8s_openapi::api::core::v1::{Node, Taint};
use kube::api::{Api, ListParams, Patch, PatchParams};
use kube::{Client, ResourceExt};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

/// Annotation prefix; the name part is the target namespace.
pub const ANNOTATION_PREFIX: &str = "prep.chaos-lab.dev/";

const CONTROL_PLANE_LABELS: &[&str] = &[
    "node-role.kubernetes.io/control-plane",
    "node-role.kubernetes.io/master",
];

pub fn annotation_key(namespace: &str) -> String {
    format!("{ANNOTATION_PREFIX}{namespace}")
}

/// What one namespace's preparation changed on one node.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Record {
    /// `scenario/variant` that owns the change.
    pub owner: String,
    /// Label key -> previous value (`None`: the label did not exist).
    pub labels: BTreeMap<String, Option<String>>,
    /// Taints chaosctl added (pre-existing identical taints are never recorded).
    pub taints: Vec<TaintKey>,
}

#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
pub struct TaintKey {
    pub key: String,
    pub effect: String,
}

fn record_of(node: &Node, key: &str) -> Option<Record> {
    node.annotations()
        .get(key)
        .and_then(|v| serde_json::from_str(v).ok())
}

fn is_control_plane(node: &Node) -> bool {
    CONTROL_PLANE_LABELS
        .iter()
        .any(|l| node.labels().contains_key(*l))
}

fn is_schedulable(node: &Node) -> bool {
    let spec = node.spec.as_ref();
    let cordoned = spec.and_then(|s| s.unschedulable).unwrap_or(false);
    let hard_tainted = spec
        .and_then(|s| s.taints.as_ref())
        .is_some_and(|t| t.iter().any(|t| t.effect != "PreferNoSchedule"));
    !cordoned && !hard_tainted
}

/// Nodes a [`NodePick`] selects. `one-worker` sticks to a node this namespace already
/// prepared (idempotent re-inject); otherwise it takes the first schedulable worker by name,
/// then the first schedulable node, then the first node.
pub fn pick_nodes<'a>(nodes: &'a [Node], pick: NodePick, namespace: &str) -> Vec<&'a Node> {
    let mut sorted: Vec<&Node> = nodes.iter().collect();
    sorted.sort_by_key(|n| n.name_any());
    match pick {
        NodePick::All => sorted,
        NodePick::OneWorker => {
            let key = annotation_key(namespace);
            let chosen = sorted
                .iter()
                .find(|n| n.annotations().contains_key(&key))
                .or_else(|| {
                    sorted
                        .iter()
                        .find(|n| is_schedulable(n) && !is_control_plane(n))
                })
                .or_else(|| sorted.iter().find(|n| is_schedulable(n)))
                .or_else(|| sorted.first());
            chosen.into_iter().copied().collect()
        }
    }
}

/// Desired labels and taints per node name, merged across every applicable prep entry.
pub fn desired(
    nodes: &[Node],
    preps: &[NodePrep],
    lab: Lab,
    namespace: &str,
) -> BTreeMap<String, (BTreeMap<String, String>, Vec<chaos_catalog::plan::Taint>)> {
    let mut out: BTreeMap<String, (BTreeMap<String, String>, Vec<_>)> = BTreeMap::new();
    for prep in preps.iter().filter(|p| p.applies_to(lab)) {
        for node in pick_nodes(nodes, prep.nodes, namespace) {
            let entry = out.entry(node.name_any()).or_default();
            entry
                .0
                .extend(prep.labels.iter().map(|(k, v)| (k.clone(), v.clone())));
            for t in &prep.taints {
                if !entry.1.contains(t) {
                    entry.1.push(t.clone());
                }
            }
        }
    }
    out
}

/// Merge patch that applies `labels` / `taints` to `node` and records the change, or `None`
/// when the node already looks right. Errors if another variant prepared this node for the
/// same namespace.
pub fn prep_patch(
    node: &Node,
    labels: &BTreeMap<String, String>,
    taints: &[chaos_catalog::plan::Taint],
    owner: &str,
    namespace: &str,
) -> Result<Option<Value>> {
    let key = annotation_key(namespace);
    let mut record = match record_of(node, &key) {
        Some(r) if r.owner != owner => bail!(
            "node {} is already prepared by {} for namespace {namespace}; reset that first",
            node.name_any(),
            r.owner
        ),
        Some(r) => r,
        None => Record {
            owner: owner.to_owned(),
            ..Record::default()
        },
    };
    let current = node.labels();
    let mut label_patch = Map::new();
    for (k, v) in labels {
        if current.get(k) == Some(v) {
            continue;
        }
        record
            .labels
            .entry(k.clone())
            .or_insert_with(|| current.get(k).cloned());
        label_patch.insert(k.clone(), Value::String(v.clone()));
    }
    let mut node_taints: Vec<Taint> = node
        .spec
        .as_ref()
        .and_then(|s| s.taints.clone())
        .unwrap_or_default();
    let mut taints_changed = false;
    for t in taints {
        let exists = node_taints
            .iter()
            .any(|n| n.key == t.key && n.effect == t.effect);
        if exists {
            continue;
        }
        node_taints.push(Taint {
            key: t.key.clone(),
            value: t.value.clone(),
            effect: t.effect.clone(),
            time_added: None,
        });
        record.taints.push(TaintKey {
            key: t.key.clone(),
            effect: t.effect.clone(),
        });
        taints_changed = true;
    }
    if label_patch.is_empty() && !taints_changed {
        return Ok(None);
    }
    let mut patch = json!({
        "metadata": {
            "resourceVersion": node.resource_version(),
            "labels": label_patch,
            "annotations": { key: serde_json::to_string(&record)? },
        }
    });
    if taints_changed {
        patch["spec"] = json!({ "taints": node_taints });
    }
    Ok(Some(patch))
}

/// Merge patch that undoes this namespace's preparation of `node` if it belongs to
/// `scenario` (any variant).
pub fn revert_patch(node: &Node, scenario: &str, namespace: &str) -> Option<Value> {
    let key = annotation_key(namespace);
    let record = record_of(node, &key)?;
    if record.owner.split('/').next() != Some(scenario) {
        return None;
    }
    let labels: Map<String, Value> = record
        .labels
        .iter()
        .map(|(k, prev)| (k.clone(), prev.clone().map_or(Value::Null, Value::String)))
        .collect();
    let remaining: Vec<Taint> = node
        .spec
        .as_ref()
        .and_then(|s| s.taints.clone())
        .unwrap_or_default()
        .into_iter()
        .filter(|t| {
            !record
                .taints
                .iter()
                .any(|r| r.key == t.key && r.effect == t.effect)
        })
        .collect();
    let mut patch = json!({
        "metadata": {
            "resourceVersion": node.resource_version(),
            "labels": labels,
            "annotations": { key: Value::Null },
        }
    });
    if !record.taints.is_empty() {
        patch["spec"] = json!({
            "taints": if remaining.is_empty() { Value::Null } else { serde_json::to_value(&remaining).unwrap_or(Value::Null) }
        });
    }
    Some(patch)
}

/// Human-readable description of a prep (for `--dry-run` and logs).
pub fn describe(prep: &NodePrep) -> String {
    let mut parts: Vec<String> = prep
        .labels
        .iter()
        .map(|(k, v)| format!("{k}={v}"))
        .collect();
    parts.extend(prep.taints.iter().map(|t| {
        format!(
            "taint {}{}:{}",
            t.key,
            t.value
                .as_deref()
                .map(|v| format!("={v}"))
                .unwrap_or_default(),
            t.effect
        )
    }));
    let nodes = match prep.nodes {
        NodePick::OneWorker => "one worker node",
        NodePick::All => "every node",
    };
    format!("{nodes}: {}", parts.join(", "))
}

/// Applies every prep entry for `lab`. Returns one line per changed node.
pub async fn apply(
    client: &Client,
    preps: &[NodePrep],
    lab: Lab,
    owner: &str,
    namespace: &str,
) -> Result<Vec<String>> {
    if !preps.iter().any(|p| p.applies_to(lab)) {
        return Ok(vec![]);
    }
    let api: Api<Node> = Api::all(client.clone());
    let nodes = api
        .list(&ListParams::default())
        .await
        .context("listing nodes")?
        .items;
    let mut out = Vec::new();
    for (name, (labels, taints)) in desired(&nodes, preps, lab, namespace) {
        let node = nodes
            .iter()
            .find(|n| n.name_any() == name)
            .context("node vanished")?;
        if let Some(patch) = prep_patch(node, &labels, &taints, owner, namespace)? {
            api.patch(&name, &PatchParams::default(), &Patch::Merge(&patch))
                .await
                .with_context(|| format!("preparing node/{name}"))?;
            out.push(format!("node/{name} prepared ({owner})"));
        } else {
            out.push(format!("node/{name} already prepared"));
        }
    }
    Ok(out)
}

/// Reverts every node prepared for `namespace` by a variant of `scenario`.
pub async fn revert(client: &Client, scenario: &str, namespace: &str) -> Result<Vec<String>> {
    let api: Api<Node> = Api::all(client.clone());
    let nodes = api
        .list(&ListParams::default())
        .await
        .context("listing nodes")?
        .items;
    let mut out = Vec::new();
    for node in &nodes {
        if let Some(patch) = revert_patch(node, scenario, namespace) {
            let name = node.name_any();
            api.patch(&name, &PatchParams::default(), &Patch::Merge(&patch))
                .await
                .with_context(|| format!("reverting node/{name}"))?;
            out.push(format!("node/{name} restored"));
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use chaos_catalog::plan::Taint as PlanTaint;

    use super::*;

    fn node(name: &str, labels: &[(&str, &str)], taints: &[(&str, &str)]) -> Node {
        serde_json::from_value(json!({
            "metadata": {
                "name": name,
                "resourceVersion": "7",
                "labels": labels.iter().map(|(k, v)| ((*k).to_owned(), json!(v))).collect::<Map<_, _>>(),
            },
            "spec": {
                "taints": taints.iter().map(|(k, e)| json!({"key": k, "effect": e})).collect::<Vec<_>>(),
            },
        }))
        .unwrap()
    }

    fn gpu_prep() -> NodePrep {
        NodePrep {
            nodes: NodePick::OneWorker,
            labs: vec![],
            labels: BTreeMap::from([("workload".into(), "gpu".into())]),
            taints: vec![PlanTaint {
                key: "nvidia.com/gpu".into(),
                value: Some("true".into()),
                effect: "NoSchedule".into(),
            }],
        }
    }

    /// Applies a merge patch's labels / annotations / taints to a node (enough of RFC 7386
    /// for these tests).
    fn merge(node: &Node, patch: &Value) -> Node {
        let mut v = serde_json::to_value(node).unwrap();
        for field in ["labels", "annotations"] {
            if let Some(map) = patch["metadata"][field].as_object() {
                let target = v["metadata"]
                    .as_object_mut()
                    .unwrap()
                    .entry(field)
                    .or_insert(json!({}));
                for (k, val) in map {
                    if val.is_null() {
                        target.as_object_mut().unwrap().remove(k);
                    } else {
                        target[k] = val.clone();
                    }
                }
            }
        }
        if let Some(spec) = patch.get("spec") {
            v["spec"]["taints"] = spec["taints"].clone();
        }
        serde_json::from_value(v).unwrap()
    }

    #[test]
    fn picks_a_schedulable_worker() {
        let nodes = vec![
            node("b-agent", &[], &[]),
            node(
                "a-server",
                &[("node-role.kubernetes.io/control-plane", "true")],
                &[],
            ),
            node("c-agent", &[], &[("dedicated", "NoSchedule")]),
        ];
        let picked = pick_nodes(&nodes, NodePick::OneWorker, "cl-x");
        assert_eq!(picked[0].name_any(), "b-agent");
        assert_eq!(pick_nodes(&nodes, NodePick::All, "cl-x").len(), 3);

        let only_cp = vec![node(
            "a-server",
            &[("node-role.kubernetes.io/control-plane", "true")],
            &[],
        )];
        assert_eq!(
            pick_nodes(&only_cp, NodePick::OneWorker, "cl-x")[0].name_any(),
            "a-server"
        );
    }

    #[test]
    fn prep_then_revert_restores_previous_state() {
        let before = node(
            "agent-0",
            &[("workload", "batch"), ("keep", "me")],
            &[("existing", "NoSchedule")],
        );
        let prep = gpu_prep();
        let patch = prep_patch(
            &before,
            &prep.labels,
            &prep.taints,
            "pods-pending/taint-selector-mismatch",
            "cl-t",
        )
        .unwrap()
        .unwrap();
        assert_eq!(patch["metadata"]["resourceVersion"], "7");
        let prepared = merge(&before, &patch);
        assert_eq!(prepared.labels()["workload"], "gpu");
        let taints = prepared.spec.as_ref().unwrap().taints.as_ref().unwrap();
        assert_eq!(taints.len(), 2);

        // Idempotent: nothing left to do.
        assert!(
            prep_patch(
                &prepared,
                &prep.labels,
                &prep.taints,
                "pods-pending/taint-selector-mismatch",
                "cl-t"
            )
            .unwrap()
            .is_none()
        );
        // Another variant may not take over the same namespace's prep.
        assert!(
            prep_patch(
                &prepared,
                &prep.labels,
                &prep.taints,
                "pods-pending/other",
                "cl-t"
            )
            .is_err()
        );
        // Other scenarios / namespaces are not reverted.
        assert!(revert_patch(&prepared, "pod-oomkilled", "cl-t").is_none());
        assert!(revert_patch(&prepared, "pods-pending", "cl-other").is_none());

        let undo = revert_patch(&prepared, "pods-pending", "cl-t").unwrap();
        let after = merge(&prepared, &undo);
        assert_eq!(after.labels(), before.labels());
        assert!(!after.annotations().contains_key(&annotation_key("cl-t")));
        let taints = after.spec.as_ref().unwrap().taints.as_ref().unwrap();
        assert_eq!(taints.len(), 1);
        assert_eq!(taints[0].key, "existing");
    }

    #[test]
    fn new_labels_are_removed_and_existing_taints_untouched() {
        let before = node("n", &[], &[("nvidia.com/gpu", "NoSchedule")]);
        let prep = gpu_prep();
        let patch = prep_patch(&before, &prep.labels, &prep.taints, "s/v", "ns")
            .unwrap()
            .unwrap();
        assert!(patch.get("spec").is_none(), "taint already present");
        let prepared = merge(&before, &patch);
        let undo = revert_patch(&prepared, "s", "ns").unwrap();
        assert!(undo["metadata"]["labels"]["workload"].is_null());
        assert!(undo.get("spec").is_none());
    }

    #[test]
    fn desired_merges_entries_and_filters_labs() {
        let nodes = vec![node("a", &[], &[]), node("b", &[], &[])];
        let zones = NodePrep {
            nodes: NodePick::All,
            labs: vec![Lab::Local],
            labels: BTreeMap::from([("zone".into(), "z".into())]),
            taints: vec![],
        };
        let d = desired(&nodes, &[gpu_prep(), zones.clone()], Lab::Local, "ns");
        assert_eq!(d["a"].0.len(), 2);
        assert_eq!(d["a"].1.len(), 1);
        assert_eq!(d["b"].0.len(), 1);
        let d = desired(&nodes, &[zones], Lab::Eks, "ns");
        assert!(d.is_empty());
        assert!(describe(&gpu_prep()).contains("taint nvidia.com/gpu=true:NoSchedule"));
    }
}
