//! Waiting for [`Condition`]s (`--wait-for`, `waitFor:` in plans).
//!
//! Evaluation is a pure function of a [`ClusterState`] (tested without a cluster); polling
//! is a thin kube-rs loop.

use std::io::Write;
use std::time::{Duration, Instant};

use anyhow::{Context, Result};
use chaos_catalog::Condition;
use jiff::Timestamp;
use k8s_openapi::api::apps::v1::{Deployment, StatefulSet};
use k8s_openapi::api::core::v1::{ContainerStatus, Event, Pod};
use kube::api::{Api, ListParams};
use kube::{Client, ResourceExt};

/// What the conditions look at, listed from one namespace.
#[derive(Debug, Default, Clone)]
pub struct ClusterState {
    pub pods: Vec<Pod>,
    pub events: Vec<Event>,
    pub deployments: Vec<Deployment>,
    pub statefulsets: Vec<StatefulSet>,
}

/// Result of evaluating one condition.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Check {
    pub met: bool,
    /// Why (e.g. `pod/x container app restarted 2 times`).
    pub detail: String,
}

fn statuses(pod: &Pod) -> impl Iterator<Item = &ContainerStatus> {
    pod.status.iter().flat_map(|s| {
        s.container_statuses
            .iter()
            .flatten()
            .chain(s.init_container_statuses.iter().flatten())
    })
}

fn reasons(cs: &ContainerStatus) -> impl Iterator<Item = &str> {
    let state = cs.state.as_ref();
    let last = cs.last_state.as_ref();
    [
        state
            .and_then(|s| s.waiting.as_ref())
            .and_then(|w| w.reason.as_deref()),
        state
            .and_then(|s| s.terminated.as_ref())
            .and_then(|t| t.reason.as_deref()),
        last.and_then(|s| s.terminated.as_ref())
            .and_then(|t| t.reason.as_deref()),
    ]
    .into_iter()
    .flatten()
}

fn age(
    ts: Option<&k8s_openapi::apimachinery::pkg::apis::meta::v1::Time>,
    now: Timestamp,
) -> Option<Duration> {
    let created = ts?.0;
    let span = now.duration_since(created);
    Duration::try_from(span).ok()
}

fn available(state: &ClusterState) -> Check {
    let check = |met: bool, detail: String| Check { met, detail };
    let mut not_ready = Vec::new();
    for d in &state.deployments {
        let want = d.spec.as_ref().and_then(|s| s.replicas).unwrap_or(1);
        let st = d.status.clone().unwrap_or_default();
        let observed = st.observed_generation.unwrap_or(0) >= d.metadata.generation.unwrap_or(0);
        let ok = observed
            && st.updated_replicas.unwrap_or(0) >= want
            && st.available_replicas.unwrap_or(0) >= want
            && st.replicas.unwrap_or(0) == want;
        if !ok {
            not_ready.push(format!(
                "deployment/{} {}/{want} available",
                d.name_any(),
                st.available_replicas.unwrap_or(0)
            ));
        }
    }
    for s in &state.statefulsets {
        let want = s.spec.as_ref().and_then(|s| s.replicas).unwrap_or(1);
        let st = s.status.clone().unwrap_or_default();
        if st.available_replicas.unwrap_or(0) < want || st.updated_replicas.unwrap_or(0) < want {
            not_ready.push(format!(
                "statefulset/{} {}/{want} available",
                s.name_any(),
                st.available_replicas.unwrap_or(0)
            ));
        }
    }
    if not_ready.is_empty() {
        check(true, "all workloads available".into())
    } else {
        check(false, not_ready.join(", "))
    }
}

/// Evaluates `cond` against `state`; `elapsed` is the time since the wait began.
pub fn evaluate(
    cond: &Condition,
    state: &ClusterState,
    now: Timestamp,
    elapsed: Duration,
) -> Check {
    let check = |met: bool, detail: String| Check { met, detail };
    match cond {
        Condition::Available => available(state),
        Condition::Restarts(n) => {
            let best = state
                .pods
                .iter()
                .flat_map(|p| statuses(p).map(move |c| (p, c)))
                .max_by_key(|(_, c)| c.restart_count);
            match best {
                Some((p, c)) => check(
                    c.restart_count >= i32::try_from(*n).unwrap_or(i32::MAX),
                    format!(
                        "pod/{} container {} restarted {} time(s)",
                        p.name_any(),
                        c.name,
                        c.restart_count
                    ),
                ),
                None => check(false, "no container statuses yet".into()),
            }
        }
        Condition::Reason(reason) => {
            let hit = state.pods.iter().find_map(|p| {
                statuses(p)
                    .find(|c| reasons(c).any(|r| r == reason))
                    .map(|c| format!("pod/{} container {}", p.name_any(), c.name))
            });
            match hit {
                Some(where_) => check(true, format!("{reason} on {where_}")),
                None => check(false, format!("no container with reason {reason}")),
            }
        }
        Condition::Event { reason, contains } => {
            let hit = state.events.iter().find(|e| {
                e.reason.as_deref() == Some(reason.as_str())
                    && contains.as_ref().is_none_or(|c| {
                        e.message.as_deref().is_some_and(|m| m.contains(c.as_str()))
                    })
            });
            match hit {
                Some(e) => check(
                    true,
                    format!(
                        "event {reason}: {}",
                        e.message.as_deref().unwrap_or_default()
                    ),
                ),
                None => check(false, format!("no {cond} event yet")),
            }
        }
        Condition::Pending(min) => {
            let oldest = state
                .pods
                .iter()
                .filter(|p| p.status.as_ref().and_then(|s| s.phase.as_deref()) == Some("Pending"))
                .filter_map(|p| age(p.metadata.creation_timestamp.as_ref(), now).map(|a| (p, a)))
                .max_by_key(|(_, a)| *a);
            match oldest {
                Some((p, a)) => check(
                    a >= *min,
                    format!("pod/{} Pending for {}s", p.name_any(), a.as_secs()),
                ),
                None => check(false, "no Pending pods".into()),
            }
        }
        Condition::Elapsed(d) => check(elapsed >= *d, format!("{}s elapsed", elapsed.as_secs())),
    }
}

/// Lists what the conditions need from `namespace`.
pub async fn fetch(client: &Client, namespace: &str) -> Result<ClusterState> {
    let lp = ListParams::default();
    let pods: Api<Pod> = Api::namespaced(client.clone(), namespace);
    let events: Api<Event> = Api::namespaced(client.clone(), namespace);
    let deployments: Api<Deployment> = Api::namespaced(client.clone(), namespace);
    let statefulsets: Api<StatefulSet> = Api::namespaced(client.clone(), namespace);
    Ok(ClusterState {
        pods: pods.list(&lp).await.context("listing pods")?.items,
        events: events.list(&lp).await.context("listing events")?.items,
        deployments: deployments
            .list(&lp)
            .await
            .context("listing deployments")?
            .items,
        statefulsets: statefulsets
            .list(&lp)
            .await
            .context("listing statefulsets")?
            .items,
    })
}

/// How a wait ended.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Outcome {
    Met {
        after: Duration,
        details: Vec<String>,
    },
    TimedOut {
        after: Duration,
        unmet: Vec<String>,
    },
}

impl Outcome {
    pub fn is_met(&self) -> bool {
        matches!(self, Self::Met { .. })
    }
    pub fn after(&self) -> Duration {
        match self {
            Self::Met { after, .. } | Self::TimedOut { after, .. } => *after,
        }
    }
}

/// Polls until every condition holds at the same time, or `timeout` passes.
/// Progress lines go to `out` whenever the set of unmet details changes.
pub async fn wait_all(
    out: &mut impl Write,
    client: &Client,
    namespace: &str,
    conditions: &[Condition],
    timeout: Duration,
    poll: Duration,
) -> Result<Outcome> {
    let start = Instant::now();
    if conditions.is_empty() {
        return Ok(Outcome::Met {
            after: Duration::ZERO,
            details: vec![],
        });
    }
    let mut last_key = String::new();
    let mut last_print: Option<Instant> = None;
    loop {
        let state = fetch(client, namespace).await?;
        let elapsed = start.elapsed();
        let checks: Vec<(String, Check)> = conditions
            .iter()
            .map(|c| {
                (
                    c.to_string(),
                    evaluate(c, &state, Timestamp::now(), elapsed),
                )
            })
            .collect();
        if checks.iter().all(|(_, c)| c.met) {
            return Ok(Outcome::Met {
                after: elapsed,
                details: checks
                    .into_iter()
                    .map(|(n, c)| format!("{n}: {}", c.detail))
                    .collect(),
            });
        }
        let unmet: Vec<String> = checks
            .iter()
            .filter(|(_, c)| !c.met)
            .map(|(n, c)| format!("{n} ({})", c.detail))
            .collect();
        if elapsed >= timeout {
            return Ok(Outcome::TimedOut {
                after: elapsed,
                unmet,
            });
        }
        // Print when the set of unmet conditions changes, else every 30s.
        let key: String = checks
            .iter()
            .filter(|(_, c)| !c.met)
            .map(|(n, _)| n.as_str())
            .collect::<Vec<_>>()
            .join(",");
        if key != last_key || last_print.is_none_or(|t| t.elapsed() >= Duration::from_secs(30)) {
            writeln!(
                out,
                "  [{:>4}s] waiting: {}",
                elapsed.as_secs(),
                unmet.join("; ")
            )?;
            out.flush()?;
            last_key = key;
            last_print = Some(Instant::now());
        }
        tokio::time::sleep(
            poll.min(timeout.saturating_sub(elapsed))
                .max(Duration::from_millis(200)),
        )
        .await;
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn now() -> Timestamp {
        "2026-12-11T12:00:00Z".parse().unwrap()
    }

    fn state() -> ClusterState {
        let pod: Pod = serde_json::from_value(json!({
            "metadata": {"name": "checkout-api-1", "creationTimestamp": "2026-12-11T11:58:00Z"},
            "status": {
                "phase": "Running",
                "containerStatuses": [{
                    "name": "app", "image": "i", "imageID": "", "ready": false, "restartCount": 2,
                    "state": {"waiting": {"reason": "CrashLoopBackOff"}},
                    "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137}}
                }]
            }
        }))
        .unwrap();
        let pending: Pod = serde_json::from_value(json!({
            "metadata": {"name": "model-server-1", "creationTimestamp": "2026-12-11T11:59:00Z"},
            "status": {"phase": "Pending"}
        }))
        .unwrap();
        let event: Event = serde_json::from_value(json!({
            "metadata": {"name": "e1"},
            "involvedObject": {"kind": "Pod", "name": "model-server-1"},
            "reason": "FailedScheduling",
            "message": "0/2 nodes are available: 1 node(s) had untolerated taint {nvidia.com/gpu: true}"
        }))
        .unwrap();
        let deploy: Deployment = serde_json::from_value(json!({
            "metadata": {"name": "checkout-api", "generation": 2},
            "spec": {"replicas": 1, "selector": {}, "template": {}},
            "status": {"observedGeneration": 2, "replicas": 2, "updatedReplicas": 1, "availableReplicas": 1}
        }))
        .unwrap();
        ClusterState {
            pods: vec![pod, pending],
            events: vec![event],
            deployments: vec![deploy],
            statefulsets: vec![],
        }
    }

    fn met(cond: &str) -> bool {
        evaluate(
            &cond.parse().unwrap(),
            &state(),
            now(),
            Duration::from_secs(30),
        )
        .met
    }

    #[test]
    fn evaluates_conditions() {
        assert!(met("restarts>=2"));
        assert!(!met("restarts>=3"));
        assert!(met("reason=OOMKilled"));
        assert!(met("reason=CrashLoopBackOff"));
        assert!(!met("reason=StartError"));
        assert!(met("event=FailedScheduling"));
        assert!(met("event=FailedScheduling~untolerated taint"));
        assert!(!met("event=FailedScheduling~Insufficient cpu"));
        assert!(met("pending>=60s"));
        assert!(!met("pending>=61s"));
        assert!(met("elapsed>=30s"));
        assert!(!met("elapsed>=31s"));
        // Mid-rollout: 2 replicas exist for 1 desired, so not yet available.
        assert!(!met("available"));
        let empty = ClusterState::default();
        assert!(evaluate(&Condition::Available, &empty, now(), Duration::ZERO).met);
        assert!(!evaluate(&Condition::Restarts(0), &empty, now(), Duration::ZERO).met);
    }

    #[test]
    fn details_explain_the_result() {
        let c = evaluate(
            &"restarts>=5".parse().unwrap(),
            &state(),
            now(),
            Duration::ZERO,
        );
        assert_eq!(
            c.detail,
            "pod/checkout-api-1 container app restarted 2 time(s)"
        );
        let c = evaluate(&Condition::Available, &state(), now(), Duration::ZERO);
        assert!(
            c.detail.contains("deployment/checkout-api 1/1"),
            "{}",
            c.detail
        );
    }
}
