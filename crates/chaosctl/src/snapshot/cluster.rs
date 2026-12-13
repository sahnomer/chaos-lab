//! [`ClusterSource`] backed by a real API server (kube-rs).

use std::collections::BTreeSet;
use std::fmt::Debug;

use anyhow::{Context, Result};
use k8s_openapi::api::apps::v1::{DaemonSet, Deployment, ReplicaSet, StatefulSet};
use k8s_openapi::api::autoscaling::v2::HorizontalPodAutoscaler;
use k8s_openapi::api::batch::v1::{CronJob, Job};
use k8s_openapi::api::core::v1::{
    ConfigMap, Event, Node, PersistentVolume, PersistentVolumeClaim, Pod, Secret, Service,
};
use k8s_openapi::{ClusterResourceScope, NamespaceResourceScope};
use kube::api::{Api, ListParams, LogParams};
use kube::{Client, Resource};
use serde::Serialize;
use serde::de::DeserializeOwned;
use serde_json::Value;

use super::{ClusterSource, LogRequest};

/// Lists namespaced workload, config and event objects plus the cluster-scoped objects that
/// matter for scheduling diagnoses (Nodes, and PVs bound to claims in the namespace).
/// Secrets are listed so their names and keys are evidence; `collect` redacts every value.
#[derive(Clone)]
pub struct KubeCluster {
    client: Client,
}

impl Debug for KubeCluster {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("KubeCluster").finish_non_exhaustive()
    }
}

impl KubeCluster {
    pub fn new(client: Client) -> Self {
        Self { client }
    }

    async fn namespaced<K>(&self, ns: &str) -> Result<Vec<Value>>
    where
        K: Resource<Scope = NamespaceResourceScope, DynamicType = ()>
            + Clone
            + Debug
            + DeserializeOwned
            + Serialize,
    {
        let api: Api<K> = Api::namespaced(self.client.clone(), ns);
        to_values(
            api.list(&ListParams::default()).await,
            K::kind(&()).as_ref(),
        )
    }

    async fn cluster<K>(&self) -> Result<Vec<Value>>
    where
        K: Resource<Scope = ClusterResourceScope, DynamicType = ()>
            + Clone
            + Debug
            + DeserializeOwned
            + Serialize,
    {
        let api: Api<K> = Api::all(self.client.clone());
        to_values(
            api.list(&ListParams::default()).await,
            K::kind(&()).as_ref(),
        )
    }
}

fn to_values<K: Serialize + Clone>(
    list: kube::Result<kube::core::ObjectList<K>>,
    kind: &str,
) -> Result<Vec<Value>> {
    let list = list.with_context(|| format!("listing {kind}"))?;
    list.items
        .iter()
        .map(|item| serde_json::to_value(item).map_err(Into::into))
        .collect()
}

impl ClusterSource for KubeCluster {
    async fn objects(&self, ns: &str) -> Result<Vec<Value>> {
        let mut items = Vec::new();
        items.extend(self.namespaced::<Deployment>(ns).await?);
        items.extend(self.namespaced::<ReplicaSet>(ns).await?);
        items.extend(self.namespaced::<StatefulSet>(ns).await?);
        items.extend(self.namespaced::<DaemonSet>(ns).await?);
        items.extend(self.namespaced::<Job>(ns).await?);
        items.extend(self.namespaced::<CronJob>(ns).await?);
        items.extend(self.namespaced::<Pod>(ns).await?);
        items.extend(self.namespaced::<Service>(ns).await?);
        items.extend(self.namespaced::<ConfigMap>(ns).await?);
        items.extend(self.namespaced::<Secret>(ns).await?);
        items.extend(self.namespaced::<HorizontalPodAutoscaler>(ns).await?);
        let pvcs = self.namespaced::<PersistentVolumeClaim>(ns).await?;
        let bound: BTreeSet<String> = pvcs
            .iter()
            .filter_map(|p| {
                p.pointer("/spec/volumeName")
                    .and_then(Value::as_str)
                    .map(str::to_owned)
            })
            .collect();
        items.extend(pvcs);
        items.extend(
            self.cluster::<PersistentVolume>()
                .await?
                .into_iter()
                .filter(|pv| {
                    let name = pv.pointer("/metadata/name").and_then(Value::as_str);
                    let claim_ns = pv
                        .pointer("/spec/claimRef/namespace")
                        .and_then(Value::as_str);
                    name.is_some_and(|n| bound.contains(n)) || claim_ns == Some(ns)
                }),
        );
        items.extend(self.cluster::<Node>().await?);
        let mut events = self.namespaced::<Event>(ns).await?;
        events.sort_by(|a, b| event_time(a).cmp(event_time(b)));
        items.extend(events);
        Ok(items)
    }

    async fn logs(&self, req: &LogRequest<'_>) -> Result<String> {
        let api: Api<Pod> = Api::namespaced(self.client.clone(), req.namespace);
        let params = LogParams {
            container: Some(req.container.to_owned()),
            previous: req.previous,
            timestamps: true,
            tail_lines: Some(req.tail_lines),
            ..LogParams::default()
        };
        Ok(api.logs(req.pod, &params).await?)
    }
}

fn event_time(e: &Value) -> &str {
    [
        "/lastTimestamp",
        "/eventTime",
        "/metadata/creationTimestamp",
    ]
    .iter()
    .find_map(|p| e.pointer(p).and_then(Value::as_str))
    .unwrap_or_default()
}
