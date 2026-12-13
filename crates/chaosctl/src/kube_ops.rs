//! Live cluster operations: server-side apply and deletion of prepared manifests.

use anyhow::{Context, Result};
use k8s_openapi::api::core::v1::Namespace;
use kube::api::{Api, DeleteParams, DynamicObject, Patch, PatchParams};
use kube::config::{KubeConfigOptions, Kubeconfig};
use kube::core::GroupVersionKind;
use kube::discovery::{self, ApiCapabilities, ApiResource, Scope};
use kube::{Client, Config};
use serde_json::json;

use crate::manifests::{FIELD_MANAGER, LABEL_MANAGED_BY, LABEL_PART_OF, display_name, name_of};

/// Builds a client from kubeconfig, optionally pinned to `context`.
pub async fn client(context: Option<&str>) -> Result<Client> {
    let config = match context {
        Some(ctx) => {
            let options = KubeConfigOptions {
                context: Some(ctx.to_owned()),
                ..KubeConfigOptions::default()
            };
            let kubeconfig = Kubeconfig::read().context("reading kubeconfig")?;
            Config::from_custom_kubeconfig(kubeconfig, &options)
                .await
                .with_context(|| format!("loading kube context `{ctx}`"))?
        }
        None => Config::infer().await.context("inferring kube config")?,
    };
    Client::try_from(config).context("building kube client")
}

/// Resolves an object's API endpoint via discovery (respecting the server's notion of scope).
async fn api_for(
    client: &Client,
    obj: &DynamicObject,
    namespace: &str,
) -> Result<(Api<DynamicObject>, Scope)> {
    let types = obj
        .types
        .as_ref()
        .context("object without apiVersion/kind")?;
    let gvk = GroupVersionKind::try_from(types).context("parsing apiVersion")?;
    let (resource, caps): (ApiResource, ApiCapabilities) = discovery::pinned_kind(client, &gvk)
        .await
        .with_context(|| format!("discovering {}/{}", types.api_version, types.kind))?;
    let api = match caps.scope {
        Scope::Namespaced => Api::namespaced_with(client.clone(), namespace, &resource),
        Scope::Cluster => Api::all_with(client.clone(), &resource),
    };
    Ok((api, caps.scope))
}

/// Server-side applies the namespace (if needed) and then every object, in order.
pub async fn apply(
    client: &Client,
    objects: &[DynamicObject],
    namespace: &str,
) -> Result<Vec<String>> {
    let params = PatchParams::apply(FIELD_MANAGER).force();
    let namespaces: Api<Namespace> = Api::all(client.clone());
    let ns = json!({
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": namespace, "labels": {LABEL_PART_OF: "chaos-lab", LABEL_MANAGED_BY: FIELD_MANAGER}},
    });
    namespaces
        .patch(namespace, &params, &Patch::Apply(&ns))
        .await
        .with_context(|| format!("ensuring namespace {namespace}"))?;

    let mut applied = Vec::with_capacity(objects.len());
    for obj in objects {
        let (api, scope) = api_for(client, obj, namespace).await?;
        let mut obj = obj.clone();
        if scope == Scope::Cluster {
            obj.metadata.namespace = None;
        }
        api.patch(name_of(&obj), &params, &Patch::Apply(&obj))
            .await
            .with_context(|| format!("applying {}", display_name(&obj)))?;
        applied.push(display_name(&obj));
    }
    Ok(applied)
}

/// Outcome of deleting one object.
#[derive(Debug, PartialEq, Eq)]
pub enum Deleted {
    Removed(String),
    NotFound(String),
}

/// Deletes objects in reverse apply order; missing objects are not an error.
pub async fn delete(
    client: &Client,
    objects: &[DynamicObject],
    namespace: &str,
) -> Result<Vec<Deleted>> {
    let mut out = Vec::with_capacity(objects.len());
    for obj in objects.iter().rev() {
        let (api, _) = api_for(client, obj, namespace).await?;
        let name = display_name(obj);
        match api.delete(name_of(obj), &DeleteParams::background()).await {
            Ok(_) => out.push(Deleted::Removed(name)),
            Err(kube::Error::Api(status)) if status.is_not_found() => {
                out.push(Deleted::NotFound(name));
            }
            Err(e) => return Err(e).with_context(|| format!("deleting {name}")),
        }
    }
    Ok(out)
}

/// Deletes the namespace itself (used by `reset --delete-namespace`).
pub async fn delete_namespace(client: &Client, namespace: &str) -> Result<bool> {
    let api: Api<Namespace> = Api::all(client.clone());
    match api.delete(namespace, &DeleteParams::background()).await {
        Ok(_) => Ok(true),
        Err(kube::Error::Api(status)) if status.is_not_found() => Ok(false),
        Err(e) => Err(e).with_context(|| format!("deleting namespace {namespace}")),
    }
}
